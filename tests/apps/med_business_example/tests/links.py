"""Call an optional provider as the registered reference application."""


def register(callback, message):
    return callback(message)


def send(service, **values):
    return service.send_link(**values)
