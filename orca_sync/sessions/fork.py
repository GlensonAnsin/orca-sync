def fork_line(line: bytes, old_sid: str, new_sid: str) -> bytes:
    """Re-label a session line. Session ids are UUIDs, so a plain byte replace is safe."""
    return line.replace(old_sid.encode(), new_sid.encode())
