"""Amazon Transcribe and Claude on Amazon Bedrock, in ``sa-east-1``, through the core's ``OutboundService``.

ADR 1, "Provedor": the platform's AWS account, under the AWS DPA; the clinic hires nothing. Every
request is signed here with Signature Version 4 (the standard library's ``hmac`` and ``hashlib``;
no SDK, AGENTS.md "Proibido"), from the credential the system job reads with ``AppSecretService``.

Transcription is a batch job: the audio goes to the platform's bucket (``PutObject``, encrypted at
rest), ``StartTranscriptionJob`` reads it in Brazilian Portuguese and writes the transcript to the
same bucket; ``GetTranscriptionJob`` says when it is done, the transcript is read, and the audio,
the transcript and the job are removed from AWS (``discard``, which the job calls once the transcript
is kept). The keys are the request's ``sysid``.

Nothing of the credential, the audio or the text goes to a log, an error or an address. A failure
keeps only a short code (``ProviderError``).
"""

from __future__ import annotations

import hashlib
import hmac
import json
import re
from collections.abc import Iterable
from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote

from .base import Completion, ProviderRefused, ProviderSettings, ProviderUnavailable

REGION = "sa-east-1"
S3_HOST = f"s3.{REGION}.amazonaws.com"
TRANSCRIBE_HOST = f"transcribe.{REGION}.amazonaws.com"
BEDROCK_HOST = f"bedrock-runtime.{REGION}.amazonaws.com"
# The model, in one place (ADR 1): Claude Sonnet 5.6 through the global cross-region inference
# profile, which ``sa-east-1`` calls. It runs with the account's data retention mode ``none``; a model
# that needs 30-day retention (Claude Opus 5.6, the Fable family) does not serve here. A new model is
# a change with its own test.
MODEL_ID = "global.anthropic.claude-sonnet-5-6"
# How long one request may take, in seconds. The model answers only after it wrote everything, and an
# hour of audio is up to 12 MiB; the other calls keep the core's 20 s.
MODEL_TIMEOUT = 240
AUDIO_TIMEOUT = 180
LANGUAGE_CODE = "pt-BR"
# A consultation has the physician, the patient and, sometimes, a companion.
MAX_SPEAKERS = 3
# The transcript of one consultation: far under this; the JSON of a long one is a few hundred KiB.
TRANSCRIPT_MAX_BYTES = 8 * 1024 * 1024
ANSWER_MAX_BYTES = 1024 * 1024
MEDIA_FORMATS = frozenset({"webm", "ogg", "mp4"})
_CONTENT_TYPES = {"webm": "audio/webm", "ogg": "audio/ogg", "mp4": "audio/mp4"}
_BUCKET = re.compile(r"[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]")
_KEY = re.compile(r"[0-9a-f]{32}")
_EMPTY_HASH = hashlib.sha256(b"").hexdigest()
# The AWS error types that are worth a new try (throttling and the service's own failure).
_RETRYABLE = frozenset(
    {
        "ThrottlingException",
        "Throttling",
        "TooManyRequestsException",
        "LimitExceededException",
        "ServiceUnavailableException",
        "ServiceUnavailable",
        "InternalFailureException",
        "InternalFailure",
        "InternalServerException",
        "InternalError",
        "ModelNotReadyException",
        "ModelTimeoutException",
        "RequestTimeout",
        "SlowDown",
    }
)


# --- Signature Version 4 ----------------------------------------------------------------------


def _uri_encode(text: str) -> str:
    """RFC 3986 encoding as SigV4 wants it: only ``A-Z a-z 0-9 - _ . ~`` stay as they are."""
    return quote(text, safe="-_.~")


def encoded_path(segments: Iterable[str]) -> str:
    """The URL's path from its raw segments, each encoded once."""
    return "/" + "/".join(_uri_encode(segment) for segment in segments)


def signing_key(secret_access_key: str, date: str, region: str, service: str) -> bytes:
    key = hmac.new(f"AWS4{secret_access_key}".encode(), date.encode(), hashlib.sha256).digest()
    for part in (region, service, "aws4_request"):
        key = hmac.new(key, part.encode(), hashlib.sha256).digest()
    return key


def canonical_request(
    *,
    method: str,
    path: str,
    query: Iterable[tuple[str, str]] = (),
    headers: dict[str, str],
    payload_hash: str,
    encode_path_again: bool,
) -> tuple[str, str]:
    """The canonical request and its signed headers.

    ``path`` is the URL's path, already encoded once. Every service but S3 encodes it a second time
    in the canonical request (AWS's "Create a canonical request").
    """
    canonical_path = path or "/"
    if encode_path_again:
        canonical_path = "/".join(_uri_encode(segment) for segment in canonical_path.split("/"))
    canonical_query = "&".join(
        f"{name}={value}" for name, value in sorted((_uri_encode(name), _uri_encode(value)) for name, value in query)
    )
    normalized = sorted((name.lower(), " ".join(value.strip().split())) for name, value in headers.items())
    canonical_headers = "".join(f"{name}:{value}\n" for name, value in normalized)
    signed_headers = ";".join(name for name, _ in normalized)
    return (
        "\n".join((method.upper(), canonical_path, canonical_query, canonical_headers, signed_headers, payload_hash)),
        signed_headers,
    )


def authorization(
    *,
    method: str,
    path: str,
    query: Iterable[tuple[str, str]] = (),
    headers: dict[str, str],
    payload_hash: str,
    access_key_id: str,
    secret_access_key: str,
    region: str,
    service: str,
    amz_date: str,
) -> str:
    """The ``Authorization`` header of one request. ``headers`` must have ``host`` and ``x-amz-date``."""
    request, signed_headers = canonical_request(
        method=method,
        path=path,
        query=query,
        headers=headers,
        payload_hash=payload_hash,
        encode_path_again=service != "s3",
    )
    date = amz_date[:8]
    scope = f"{date}/{region}/{service}/aws4_request"
    to_sign = "\n".join(("AWS4-HMAC-SHA256", amz_date, scope, hashlib.sha256(request.encode()).hexdigest()))
    signature = hmac.new(signing_key(secret_access_key, date, region, service), to_sign.encode(), hashlib.sha256)
    return (
        f"AWS4-HMAC-SHA256 Credential={access_key_id}/{scope}, "
        f"SignedHeaders={signed_headers}, Signature={signature.hexdigest()}"
    )


def _now() -> str:
    return datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")


# --- One signed call --------------------------------------------------------------------------


def _error_type(response: Any) -> str:
    """AWS's error type, from the header or the body (JSON or S3's XML); never its message."""
    found = response.header("x-amzn-errortype").split(":")[0]
    if found:
        return found
    body = response.content()[:4096]
    try:
        data = json.loads(body or b"null")
    except ValueError:
        match = re.search(rb"<Code>([A-Za-z]{1,64})</Code>", body)
        return match.group(1).decode() if match else ""
    if isinstance(data, dict):
        found = str(data.get("__type") or data.get("code") or data.get("Code") or "")
        return found.rsplit("#", 1)[-1][:64]
    return ""


def call(
    settings: ProviderSettings,
    *,
    service: str,
    host: str,
    method: str,
    segments: tuple[str, ...] = (),
    headers: tuple[tuple[str, str], ...] = (),
    body: bytes = b"",
    max_response_bytes: int = 64 * 1024,
    timeout_seconds: int = 20,
    ok: tuple[int, ...] = (200,),
) -> Any:
    """One signed request; the response when its status is in ``ok``, else a ``ProviderError``."""
    from skeleton.service_api import Forbidden, InvalidInput, Unavailable
    from skeleton.service_api.outbound import OutboundService

    path = encoded_path(segments) if segments else "/"
    amz_date = _now()
    payload_hash = hashlib.sha256(body).hexdigest() if body else _EMPTY_HASH
    signed = {"host": host, "x-amz-date": amz_date, **{name.lower(): value for name, value in headers}}
    if service == "s3":
        signed["x-amz-content-sha256"] = payload_hash
    if settings.session_token:
        signed["x-amz-security-token"] = settings.session_token
    signed_auth = authorization(
        method=method,
        path=path,
        headers=signed,
        payload_hash=payload_hash,
        access_key_id=settings.access_key_id,
        secret_access_key=settings.secret_access_key,
        region=REGION,
        service=service,
        amz_date=amz_date,
    )
    sent = tuple((name, value) for name, value in signed.items() if name != "host")
    try:
        response = OutboundService().request(
            actor=None,
            method=method,
            url=f"https://{host}{path}",
            headers=(*sent, ("Authorization", signed_auth)),
            body=body or None,
            max_response_bytes=max_response_bytes,
            timeout_seconds=timeout_seconds,
        )
    except Unavailable:
        raise ProviderUnavailable("network_error") from None
    except (Forbidden, InvalidInput):
        raise ProviderRefused("outbound_refused") from None
    if response.status in ok:
        return response
    kind = _error_type(response)
    if response.status >= 500 or response.status == 429 or kind in _RETRYABLE:
        raise ProviderUnavailable("provider_unavailable")
    if response.status in (401, 403):
        raise ProviderRefused("credential_refused")
    raise ProviderRefused(_short(kind) or f"http_{response.status}")


def _short(kind: str) -> str:
    """``ConflictException`` → ``conflict``: the code a request keeps, never AWS's message."""
    name = kind.removesuffix("Exception")
    return re.sub(r"(?<!^)(?=[A-Z])", "_", name).lower()[:40]


def _ready(settings: ProviderSettings, key: str) -> None:
    if not settings.ready:
        raise ProviderRefused("not_configured")
    if not _BUCKET.fullmatch(settings.bucket) or ".." in settings.bucket:
        raise ProviderRefused("bucket_invalid")
    if not _KEY.fullmatch(key):
        raise ProviderRefused("key_invalid")


def _audio_key(key: str, media_format: str) -> str:
    return f"med-assistant/{key}/audio.{media_format}"


def _transcript_key(key: str) -> str:
    return f"med-assistant/{key}/transcript.json"


def _job_name(key: str) -> str:
    return f"mv-{key}"


# --- Transcription ----------------------------------------------------------------------------


class TranscribeBackend:
    """Amazon Transcribe batch, Brazilian Portuguese, with the speakers told apart."""

    label = "Amazon Transcribe"

    def _transcribe(self, settings: ProviderSettings, target: str, payload: dict[str, Any]) -> Any:
        return call(
            settings,
            service="transcribe",
            host=TRANSCRIBE_HOST,
            method="POST",
            headers=(("content-type", "application/x-amz-json-1.1"), ("x-amz-target", f"Transcribe.{target}")),
            body=json.dumps(payload, separators=(",", ":")).encode(),
        )

    def start(self, *, settings: ProviderSettings, key: str, audio: bytes, media_format: str) -> None:
        _ready(settings, key)
        if media_format not in MEDIA_FORMATS or not audio:
            raise ProviderRefused("media_invalid")
        audio_key = _audio_key(key, media_format)
        call(
            settings,
            service="s3",
            host=S3_HOST,
            method="PUT",
            segments=(settings.bucket, *audio_key.split("/")),
            headers=(("content-type", _CONTENT_TYPES[media_format]), ("x-amz-server-side-encryption", "AES256")),
            body=audio,
            timeout_seconds=AUDIO_TIMEOUT,
        )
        try:
            self._transcribe(
                settings,
                "StartTranscriptionJob",
                {
                    "TranscriptionJobName": _job_name(key),
                    "LanguageCode": LANGUAGE_CODE,
                    "MediaFormat": media_format,
                    "Media": {"MediaFileUri": f"s3://{settings.bucket}/{audio_key}"},
                    "OutputBucketName": settings.bucket,
                    "OutputKey": _transcript_key(key),
                    "Settings": {"ShowSpeakerLabels": True, "MaxSpeakerLabels": MAX_SPEAKERS},
                },
            )
        except ProviderRefused as exc:
            # The job of this key already exists: an earlier try started it.
            if exc.code != "conflict":
                raise

    def result(self, *, settings: ProviderSettings, key: str) -> str | None:
        _ready(settings, key)
        job = self._transcribe(settings, "GetTranscriptionJob", {"TranscriptionJobName": _job_name(key)}).json()
        status = str(((job or {}).get("TranscriptionJob") or {}).get("TranscriptionJobStatus") or "")
        if status in ("QUEUED", "IN_PROGRESS"):
            return None
        if status != "COMPLETED":
            raise ProviderRefused("transcription_failed")
        response = call(
            settings,
            service="s3",
            host=S3_HOST,
            method="GET",
            segments=(settings.bucket, *_transcript_key(key).split("/")),
            max_response_bytes=TRANSCRIPT_MAX_BYTES,
        )
        if response.truncated:
            raise ProviderRefused("transcript_too_large")
        try:
            text = transcript_text(response.json())
        except ValueError:
            text = ""
        if not text:
            raise ProviderRefused("transcript_empty")
        return text

    def discard(self, *, settings: ProviderSettings, key: str) -> None:
        _ready(settings, key)
        for found in (*(_audio_key(key, media) for media in sorted(MEDIA_FORMATS)), _transcript_key(key)):
            call(
                settings,
                service="s3",
                host=S3_HOST,
                method="DELETE",
                segments=(settings.bucket, *found.split("/")),
                ok=(200, 204, 404),
            )
        try:
            self._transcribe(settings, "DeleteTranscriptionJob", {"TranscriptionJobName": _job_name(key)})
        except ProviderRefused as exc:
            # Already gone (``BadRequestException`` "couldn't be found"): nothing to remove.
            if exc.code not in ("bad_request", "not_found"):
                raise


def transcript_text(data: Any) -> str:
    """The transcript, with one line per turn of a speaker when Transcribe told them apart."""
    results = (data or {}).get("results") if isinstance(data, dict) else None
    if not isinstance(results, dict):
        raise ValueError("no results")
    segments = results.get("audio_segments")
    if isinstance(segments, list) and segments:
        speakers: dict[str, int] = {}
        lines: list[str] = []
        for segment in segments:
            if not isinstance(segment, dict):
                continue
            text = str(segment.get("transcript") or "").strip()
            if not text:
                continue
            label = str(segment.get("speaker_label") or "")
            number = speakers.setdefault(label, len(speakers) + 1)
            prefix = f"Falante {number}: "
            if lines and lines[-1].startswith(prefix):
                lines[-1] = f"{lines[-1]} {text}"
            else:
                lines.append(f"{prefix}{text}")
        if lines:
            return "\n".join(lines)
    transcripts = results.get("transcripts")
    if isinstance(transcripts, list) and transcripts and isinstance(transcripts[0], dict):
        return str(transcripts[0].get("transcript") or "").strip()
    raise ValueError("no transcript")


# --- Language model ---------------------------------------------------------------------------


class BedrockBackend:
    """Claude on Amazon Bedrock (the Converse API), with no sampling parameters (ADR 1)."""

    label = "Claude (Amazon Bedrock)"

    def complete(self, *, settings: ProviderSettings, system: str, prompt: str, max_tokens: int) -> Completion:
        if not (settings.access_key_id and settings.secret_access_key):
            raise ProviderRefused("not_configured")
        payload = {
            "system": [{"text": system}],
            "messages": [{"role": "user", "content": [{"text": prompt}]}],
            "inferenceConfig": {"maxTokens": max_tokens},
        }
        response = call(
            settings,
            service="bedrock",
            host=BEDROCK_HOST,
            method="POST",
            segments=("model", MODEL_ID, "converse"),
            headers=(("content-type", "application/json"), ("accept", "application/json")),
            body=json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode(),
            max_response_bytes=ANSWER_MAX_BYTES,
            timeout_seconds=MODEL_TIMEOUT,
        )
        try:
            data = response.json()
        except ValueError:
            raise ProviderRefused("answer_unreadable") from None
        return completion(data)


def completion(data: Any) -> Completion:
    """The text of a Converse answer; a refusal or a cut answer is a ``ProviderRefused``."""
    if not isinstance(data, dict):
        raise ProviderRefused("answer_unreadable")
    stop = str(data.get("stopReason") or "")
    if stop in ("guardrail_intervened", "content_filtered", "refusal"):
        raise ProviderRefused("model_refused")
    if stop == "max_tokens":
        raise ProviderRefused("answer_too_long")
    message = ((data.get("output") or {}).get("message") or {}) if isinstance(data.get("output"), dict) else {}
    blocks = message.get("content") if isinstance(message, dict) else None
    # Only the answer's text blocks; the model's reasoning blocks are not part of it.
    text = "".join(
        str(block["text"]) for block in blocks or () if isinstance(block, dict) and isinstance(block.get("text"), str)
    ).strip()
    if not text:
        raise ProviderRefused("answer_empty")
    usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
    return Completion(
        text=text,
        input_tokens=_count(usage.get("inputTokens")),
        output_tokens=_count(usage.get("outputTokens")),
    )


def _count(value: Any) -> int:
    return value if type(value) is int and value >= 0 else 0
