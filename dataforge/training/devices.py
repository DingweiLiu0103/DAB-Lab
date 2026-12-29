"""Identify a single physical CUDA device without relying on container indices."""

from uuid import UUID


def visible_uuid(cuda):
    try:
        if cuda.device_count() != 1:
            return None
        raw = cuda.get_device_properties(0).uuid
        value = UUID(bytes=raw) if isinstance(raw, bytes) else UUID(str(raw).removeprefix('GPU-'))
        return 'GPU-' + str(value) if value.int else None
    except (AttributeError, OSError, RuntimeError, TypeError, ValueError):
        return None
