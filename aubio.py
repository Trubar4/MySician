"""Mock aubio module for development without aubio C++ dependencies."""

class pitch:
    """Mock pitch detector."""
    def __init__(self, method, buf_size, hop_size, samplerate):
        self.method = method
        self.buf_size = buf_size
        self.hop_size = hop_size
        self.samplerate = samplerate
        self._unit = "Hz"
        self._tolerance = 0.15

    def set_unit(self, unit):
        self._unit = unit

    def set_tolerance(self, tolerance):
        self._tolerance = tolerance

    def get_confidence(self):
        return 0.0

    def __call__(self, signal):
        return 0.0


class onset:
    """Mock onset detector."""
    def __init__(self, method, buf_size, hop_size, samplerate):
        self.method = method
        self.buf_size = buf_size
        self.hop_size = hop_size
        self.samplerate = samplerate
        self._threshold = 0.3

    def set_threshold(self, threshold):
        self._threshold = threshold

    def __call__(self, signal):
        return 0.0
