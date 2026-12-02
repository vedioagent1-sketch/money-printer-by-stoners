"""Delivery encoders for rendered windows (Phase 9 performance, 30 Nov 2026).

x264 is the default and unchanged (veryfast, CRF 16, 2 threads). VAAPI (Intel iGPU, h264_vaapi at QP 18) is opt-in:
its quality parity point was measured on real footage/compositing windows (SSIM 0.995-0.996 against the x264
delivery clip at similar size). Character art keeps x264 by default (VAAPI QP 18 matched visually but files were
about 1.6x larger). The encoder affects output bytes, so a non-default encoder is part of the cache identity."""
ENCODERS = ('x264', 'vaapi')
VAAPI_DEVICE = '/dev/dri/renderD128'


def args(encoder, output):
    """FFmpeg arguments that follow '-i pipe:0' for one window."""
    if encoder == 'x264':
        return ['-an', '-threads', '2', '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '16', '-pix_fmt', 'yuv420p',
                '-f', 'mp4', '-n', str(output)]
    if encoder == 'vaapi':
        return ['-an', '-vf', 'format=nv12,hwupload', '-c:v', 'h264_vaapi', '-qp', '18', '-f', 'mp4', '-n', str(output)]
    raise ValueError(f'unsupported encoder {encoder!r}')


def device_args(encoder):
    """Global FFmpeg arguments (before the input) the encoder needs."""
    if encoder == 'vaapi':
        return ['-init_hw_device', f'vaapi=igpu:{VAAPI_DEVICE}', '-filter_hw_device', 'igpu']
    return []


def cache_identity(encoder):
    """Extra engine identity for the cache key: empty for the default, so existing x264 cache entries stay valid."""
    if encoder not in ENCODERS:
        raise ValueError(f'unsupported encoder {encoder!r}')
    return [] if encoder == 'x264' else [f'encoder:{encoder}:qp18']
