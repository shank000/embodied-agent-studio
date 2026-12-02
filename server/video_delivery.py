"""Read-only MJPEG delivery. Never render, observe, step or re-encode images."""
import asyncio
import math
import time

PART_PREFIX = b'--frame\r\nContent-Type: image/jpeg\r\n\r\n'
DEFAULT_FPS = 30.0
DEFAULT_MAX_KBPS = None


def _bounded(value, default, minimum, maximum):
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return default
    return min(maximum, max(minimum, number)) if math.isfinite(number) else default


def delivery_limits(params):
    """Query parameters are ceilings, not simulation or recording settings."""
    return (
        _bounded(params.get('fps'), DEFAULT_FPS, 1.0, 30.0),
        _bounded(params.get('max_kbps'), DEFAULT_MAX_KBPS, 128.0, 8192.0),
    )


async def stream_frames(request, worker, *, fps=DEFAULT_FPS,
                        max_kbps=DEFAULT_MAX_KBPS, clock=time.monotonic,
                        sleep=asyncio.sleep):
    # Preserve the original 30 FPS and no extra byte cap unless requested.
    # Also bound direct callers. Explicit rate limits use decimal kilobits/second.
    fps, max_kbps = delivery_limits({'fps': fps, 'max_kbps': max_kbps})
    last = object()
    last_sent = None
    next_send = 0.0
    add_viewer = getattr(worker, 'add_stream_viewer', None)
    remove_viewer = getattr(worker, 'remove_stream_viewer', None)
    if add_viewer is not None:
        add_viewer()
    try:
        yield PART_PREFIX
        while not await request.is_disconnected() and not worker.failure:
            now = clock()
            if now < next_send:
                # Short cancellable waits bound disconnect latency, even for a large JPEG.
                await sleep(min(next_send - now, 0.25))
                continue
            with worker.lock:
                frame_id, jpeg = worker.frame, worker.jpeg
            if jpeg and (frame_id != last or last_sent is None or now - last_sent >= 1.0):
                last, last_sent = frame_id, now
                chunk = jpeg + b'\r\n' + PART_PREFIX
                # One existing frame is the allowed initial burst. Subsequent frames
                # pay for actual payload bytes only when a byte cap is requested.
                # No queue, catch-up loop or encoder.
                interval = 1.0 / fps
                if max_kbps is not None:
                    interval = max(interval, len(chunk) * 8.0 / (max_kbps * 1000.0))
                next_send = now + interval
                # Complete headers for the NEXT part make Chromium publish this JPEG
                # immediately, including when paused. Repeats still flush HTTPS proxies.
                yield chunk
            else:
                next_send = now + 1.0 / fps
    finally:
        if remove_viewer is not None:
            remove_viewer()
