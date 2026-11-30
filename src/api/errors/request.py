class UnsupportedMediaError(Exception):
    """Unsupported media error"""

    def __init__(self, message):
        super().__init__(message)
        
        self.message = message

class TaskNotFoundError(Exception):
    """Task not found error"""
    
    def __init__(self, message):
        super().__init__(message)
        
        self.message = message

class SheetReadError(Exception):
    """ Sheet read error"""

    def __init__(self, message: str):
        super().__init__(message)

        self.message = message

class MidiReadError(Exception):
    """MIDI read error"""

    def __init__(self, message: str):
        super().__init__(message)

        self.message = message