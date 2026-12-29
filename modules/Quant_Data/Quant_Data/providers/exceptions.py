"""Provider-specific exceptions."""


class ProviderError(RuntimeError):
    """Base exception for provider failures."""


class ProviderNotConfiguredError(ProviderError):
    """Raised when a requested provider has no configuration."""


class ProviderNotFoundError(ProviderError):
    """Raised when a configured provider implementation is unavailable."""


class ProviderContractError(ProviderError):
    """Raised when a provider violates its declared data contract."""


class ProviderAccessDeniedError(ProviderError):
    """The provider explicitly refused access; stop the collection, do not retry."""

    def __init__(self, status_code: int):
        self.status_code = status_code
        super().__init__(
            f"Provider access refused (HTTP {status_code}); collection stopped. "
            "Resume only after access or rate-limit conditions are resolved."
        )


def access_denied_status(error: BaseException) -> int | None:
    """Recognize structured access/limit responses, including wrapped errors.

    Never infer denial from arbitrary message strings. A requests.Response on
    error status is falsey, so inspect its status_code without a truth test.
    """
    seen = set()
    pending = [error]
    while pending:
        current = pending.pop()
        if id(current) in seen:
            continue
        seen.add(id(current))
        if isinstance(current, ProviderAccessDeniedError):
            return current.status_code
        response = getattr(current, "response", None)
        for candidate in (getattr(current, "status_code", None),
                          getattr(response, "status_code", None),
                          getattr(current, "code", None)):
            if isinstance(candidate, int) and candidate in (401, 403, 429):
                return int(candidate)
        if current.__cause__ is not None:
            pending.append(current.__cause__)
        elif not current.__suppress_context__ and current.__context__ is not None:
            pending.append(current.__context__)
    return None
