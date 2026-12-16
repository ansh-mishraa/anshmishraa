class AppError(Exception):
    def __init__(self, message: str) -> None:
        self.message = message
        super().__init__(message)


class SettingsError(AppError):
    pass


class MissingSecretError(SettingsError):
    pass


class ConflictError(AppError):
    pass


class NotFoundError(AppError):
    pass


class ValidationAppError(AppError):
    pass
