"""The real backends: Signature Version 4 against AWS's examples, Transcribe, S3 and Bedrock through the double.

The CI never calls AWS: every request goes to the core's ``outbound_double``, which also proves the
app only calls the hosts of its manifest. The credential never shows in an error.
"""

from __future__ import annotations

import json

import pytest

from skeleton.testing.outbound import outbound_double

from ..backends import ProviderRefused, ProviderSettings, ProviderUnavailable, aws
from . import scenario as setup

scenario = setup.scenario

SECRET = "wJalrXUtnFEMI/K7MDENG+bPxRfiCYEXAMPLEKEY"
EMPTY = "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
SETTINGS = ProviderSettings(access_key_id="AKIDEXAMPLE", secret_access_key=SECRET, bucket="medvita-assistant-test")
KEY = "0123456789abcdef0123456789abcdef"
S3 = f"https://{aws.S3_HOST}/medvita-assistant-test/med-assistant/{KEY}"
TRANSCRIBE = f"https://{aws.TRANSCRIBE_HOST}/"
CONVERSE = f"https://{aws.BEDROCK_HOST}/model/{aws.MODEL_ID}/converse"


def test_the_signing_key_is_awss_example():
    """AWS's "Derive a signing key" example (IAM, 20120215, us-east-1)."""
    key = aws.signing_key(SECRET, "20120215", "us-east-1", "iam")
    assert key.hex() == "f4780e2d9f65fa895f9c67b32ce1baf0b0d8a43505a000a1a9e090d414db404d"


def test_the_signature_is_awss_get_vanilla_vector():
    """The ``get-vanilla`` case of AWS's Signature Version 4 test suite."""
    header = aws.authorization(
        method="GET",
        path="/",
        headers={"host": "example.amazonaws.com", "x-amz-date": "20150830T123600Z"},
        payload_hash=EMPTY,
        access_key_id="AKIDEXAMPLE",
        secret_access_key=SECRET,
        region="us-east-1",
        service="service",
        amz_date="20150830T123600Z",
    )
    assert header == (
        "AWS4-HMAC-SHA256 Credential=AKIDEXAMPLE/20150830/us-east-1/service/aws4_request, "
        "SignedHeaders=host;x-amz-date, "
        "Signature=5fa00fa31553b73ebf1942676e86291e8372ff2a2260956d9b8aae1d763fbf31"
    )


def test_the_s3_signature_is_awss_get_object_example():
    """The GET Object example of S3's "Signature Calculations for the Authorization Header"."""
    header = aws.authorization(
        method="GET",
        path="/test.txt",
        headers={
            "host": "examplebucket.s3.amazonaws.com",
            "range": "bytes=0-9",
            "x-amz-content-sha256": EMPTY,
            "x-amz-date": "20130524T000000Z",
        },
        payload_hash=EMPTY,
        access_key_id="AKIAIOSFODNN7EXAMPLE",
        secret_access_key="wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY",
        region="us-east-1",
        service="s3",
        amz_date="20130524T000000Z",
    )
    assert header.endswith("Signature=f0e8bdb87c964420e857bd35b5d6ed310bd44f0170aba48dd91039c6036bdb41")


def test_the_path_is_encoded_twice_except_for_s3():
    request, _ = aws.canonical_request(
        method="POST",
        path=aws.encoded_path(("model", "a:b", "converse")),
        headers={"host": "h"},
        payload_hash=EMPTY,
        encode_path_again=True,
    )
    assert request.splitlines()[1] == "/model/a%253Ab/converse"
    request, _ = aws.canonical_request(
        method="PUT",
        path=aws.encoded_path(("bucket", "a b")),
        headers={"host": "h"},
        payload_hash=EMPTY,
        encode_path_again=False,
    )
    assert request.splitlines()[1] == "/bucket/a%20b"


def test_the_transcription_puts_the_audio_starts_reads_and_removes(scenario):
    backend = aws.TranscribeBackend()
    transcript = {
        "results": {
            "transcripts": [{"transcript": "Bom dia. Dor de cabeça."}],
            "audio_segments": [
                {"speaker_label": "spk_0", "transcript": "Bom dia."},
                {"speaker_label": "spk_1", "transcript": "Dor de cabeça."},
                {"speaker_label": "spk_1", "transcript": "Há três dias."},
            ],
        }
    }
    with outbound_double() as outbound, scenario.clinic.as_system():
        outbound.respond("PUT", f"{S3}/audio.webm", status=200)
        outbound.respond(
            "POST", TRANSCRIBE, status=200, json={"TranscriptionJob": {"TranscriptionJobStatus": "QUEUED"}}
        )
        backend.start(settings=SETTINGS, key=KEY, audio=setup.WEBM, media_format="webm")
        outbound.respond("POST", TRANSCRIBE, json={"TranscriptionJob": {"TranscriptionJobStatus": "IN_PROGRESS"}})
        assert backend.result(settings=SETTINGS, key=KEY) is None
        outbound.respond("POST", TRANSCRIBE, json={"TranscriptionJob": {"TranscriptionJobStatus": "COMPLETED"}})
        outbound.respond("GET", f"{S3}/transcript.json", json=transcript)
        text = backend.result(settings=SETTINGS, key=KEY)
        for name in ("audio.mp4", "audio.ogg", "audio.webm", "transcript.json"):
            outbound.respond("DELETE", f"{S3}/{name}", status=204)
        outbound.respond("POST", TRANSCRIBE, json={})
        backend.discard(settings=SETTINGS, key=KEY)
        outbound.assert_all_used()
    assert text == "Falante 1: Bom dia.\nFalante 2: Dor de cabeça. Há três dias."
    put, start = outbound.requests[0], outbound.requests[1]
    assert (put.timeout_seconds, start.timeout_seconds) == (aws.AUDIO_TIMEOUT, 20)
    assert put.body == setup.WEBM and put.headers["x-amz-server-side-encryption"] == "AES256"
    assert put.headers["x-amz-content-sha256"] != EMPTY and put.headers["Authorization"].startswith(
        "AWS4-HMAC-SHA256 Credential=AKIDEXAMPLE/"
    )
    assert "/sa-east-1/s3/aws4_request" in put.headers["Authorization"]
    assert start.headers["x-amz-target"] == "Transcribe.StartTranscriptionJob"
    assert start.json() == {
        "TranscriptionJobName": f"mv-{KEY}",
        "LanguageCode": "pt-BR",
        "MediaFormat": "webm",
        "Media": {"MediaFileUri": f"s3://medvita-assistant-test/med-assistant/{KEY}/audio.webm"},
        "OutputBucketName": "medvita-assistant-test",
        "OutputKey": f"med-assistant/{KEY}/transcript.json",
        "Settings": {"ShowSpeakerLabels": True, "MaxSpeakerLabels": 3},
    }
    assert outbound.requests[-1].headers["x-amz-target"] == "Transcribe.DeleteTranscriptionJob"
    assert all(SECRET not in json.dumps(dict(item.headers)) for item in outbound.requests)


def test_a_job_already_started_is_not_an_error(scenario):
    with outbound_double() as outbound, scenario.clinic.as_system():
        outbound.respond("PUT", f"{S3}/audio.ogg")
        outbound.respond("POST", TRANSCRIBE, status=400, json={"__type": "ConflictException", "Message": "exists"})
        aws.TranscribeBackend().start(settings=SETTINGS, key=KEY, audio=b"OggS", media_format="ogg")


@pytest.mark.parametrize(
    ("status", "body", "error", "code"),
    [
        (500, {"__type": "InternalFailureException"}, ProviderUnavailable, "provider_unavailable"),
        (400, {"__type": "ThrottlingException"}, ProviderUnavailable, "provider_unavailable"),
        (429, {}, ProviderUnavailable, "provider_unavailable"),
        (403, {"__type": "AccessDeniedException", "Message": SECRET}, ProviderRefused, "credential_refused"),
        (400, {"__type": "ValidationException", "message": "bad"}, ProviderRefused, "validation"),
    ],
)
def test_the_providers_errors_are_a_new_try_or_a_refusal(scenario, status, body, error, code):
    with outbound_double() as outbound, scenario.clinic.as_system():
        outbound.respond("POST", CONVERSE, status=status, json=body)
        with pytest.raises(error) as raised:
            aws.BedrockBackend().complete(settings=SETTINGS, system="s", prompt="p", max_tokens=10)
    assert raised.value.code == code and SECRET not in str(raised.value)


def test_a_network_failure_is_a_new_try(scenario):
    with outbound_double() as outbound, scenario.clinic.as_system():
        outbound.fail("POST", CONVERSE)
        with pytest.raises(ProviderUnavailable):
            aws.BedrockBackend().complete(settings=SETTINGS, system="s", prompt="p", max_tokens=10)


def test_bedrock_answers_by_converse_without_sampling_parameters(scenario):
    answer = {
        "output": {"message": {"role": "assistant", "content": [{"reasoningContent": {}}, {"text": '{"drafts": []}'}]}},
        "stopReason": "end_turn",
        "usage": {"inputTokens": 120, "outputTokens": 30},
    }
    with outbound_double() as outbound, scenario.clinic.as_system():
        outbound.respond("POST", CONVERSE, json=answer)
        found = aws.BedrockBackend().complete(settings=SETTINGS, system="Regras", prompt="Texto", max_tokens=16000)
    assert (found.text, found.input_tokens, found.output_tokens) == ('{"drafts": []}', 120, 30)
    (request,) = outbound.requests
    assert request.json() == {
        "system": [{"text": "Regras"}],
        "messages": [{"role": "user", "content": [{"text": "Texto"}]}],
        "inferenceConfig": {"maxTokens": 16000},
    }
    assert "/sa-east-1/bedrock/aws4_request" in request.headers["Authorization"]
    assert request.timeout_seconds == aws.MODEL_TIMEOUT == 240  # It answers only when the text is done.
    assert aws.MODEL_ID == "global.anthropic.claude-sonnet-5-6"


@pytest.mark.parametrize(("stop", "code"), [("refusal", "model_refused"), ("max_tokens", "answer_too_long")])
def test_a_refusal_or_a_cut_answer_of_the_model_fails(stop, code):
    with pytest.raises(ProviderRefused) as raised:
        aws.completion({"output": {"message": {"content": [{"text": "x"}]}}, "stopReason": stop})
    assert raised.value.code == code


def test_without_the_platforms_credential_nothing_is_sent(scenario):
    with outbound_double() as outbound, scenario.clinic.as_system():
        with pytest.raises(ProviderRefused) as raised:
            aws.TranscribeBackend().start(
                settings=ProviderSettings("", ""), key=KEY, audio=setup.WEBM, media_format="webm"
            )
    assert raised.value.code == "not_configured" and outbound.requests == []
