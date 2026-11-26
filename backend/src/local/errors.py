"""botocore-compatible errors so upstream ``except ClientError`` blocks keep working."""

from __future__ import annotations

from botocore.exceptions import ClientError


def client_error(code: str, message: str, operation: str, status: int = 400) -> ClientError:
    return ClientError(
        {
            "Error": {"Code": code, "Message": message},
            "ResponseMetadata": {"HTTPStatusCode": status},
        },
        operation,
    )


class NoSuchKey(ClientError):
    """Raised by get_object for a missing key; also matches ``except ClientError``."""

    def __init__(self, key: str, operation: str = "GetObject") -> None:
        super().__init__(
            {
                "Error": {"Code": "NoSuchKey", "Message": f"The specified key does not exist: {key}"},
                "ResponseMetadata": {"HTTPStatusCode": 404},
            },
            operation,
        )


class NotFoundException(ClientError):
    def __init__(self, message: str, operation: str = "Vectors") -> None:
        super().__init__(
            {
                "Error": {"Code": "NotFoundException", "Message": message},
                "ResponseMetadata": {"HTTPStatusCode": 404},
            },
            operation,
        )
