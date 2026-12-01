class AuthenticationError(Exception):
    """No valid session, or a wrong password at sign-in"""

    def __init__(self, message: str):
        super().__init__(message)

        self.message = message
