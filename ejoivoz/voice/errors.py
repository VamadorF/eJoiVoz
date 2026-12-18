"""Errores comunes a los proveedores de TTS."""


class VoiceProviderError(Exception):
    """El proveedor de voz falló o no está configurado."""


class ProviderFeatureUnavailableError(VoiceProviderError):
    """El proveedor activo no ofrece esa función (p. ej. Voice Design en Fish Audio)."""
