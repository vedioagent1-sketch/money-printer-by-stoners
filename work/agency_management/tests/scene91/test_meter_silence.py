"""Silent-track loudness meter defect (DOE articulation test, 1 Dec 2026): ffmpeg prints `Peak: -inf dBFS` for
digital silence, which crashed soundtrack.meter and with it the HMA assemble stage."""
import shutil
import subprocess

import pytest

from studio.scene91 import soundtrack

SILENT = """[Parsed_ebur128_0 @ 0x1] Summary:

  Integrated loudness:
    I:         -70.0 LUFS
    Threshold:   0.0 LUFS

  Loudness range:
    LRA:         0.0 LU
    Threshold:   0.0 LUFS
    LRA low:     0.0 LUFS
    LRA high:    0.0 LUFS

  True peak:
    Peak:       -inf dBFS
"""
PROGRAMME = SILENT.replace('-70.0 LUFS\n    Threshold:   0.0', '-14.2 LUFS\n    Threshold: -24.4').replace(
    'LRA:         0.0', 'LRA:         5.3').replace('-inf dBFS', ' -1.6 dBFS')


def test_silence_parses_instead_of_crashing():
    m = soundtrack.parse_ebur128(SILENT)
    assert m['true_peak_dbfs'] == float('-inf') and m['integrated_lufs'] == -70.0 and m['silent'] is True


def test_programme_audio_unchanged():
    m = soundtrack.parse_ebur128(PROGRAMME)
    assert m == {'integrated_lufs': -14.2, 'lra_lu': 5.3, 'true_peak_dbfs': -1.6, 'silent': False}


def test_missing_reading_still_raises():
    with pytest.raises(ValueError, match='Peak'):
        soundtrack.parse_ebur128(SILENT.replace('Peak:       -inf dBFS', ''))


@pytest.mark.skipif(shutil.which('ffmpeg') is None, reason='needs ffmpeg')
def test_meter_on_real_silence(tmp_path):
    wav = tmp_path / 'silence.wav'
    subprocess.run(['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i', 'anullsrc=r=48000:cl=stereo', '-t', '1', str(wav)],
                   check=True)
    m = soundtrack.meter(wav)
    assert m['silent'] is True and m['true_peak_dbfs'] == float('-inf')


@pytest.mark.skipif(shutil.which('ffmpeg') is None, reason='needs ffmpeg')
def test_assemble_reports_silence_as_a_problem(tmp_path):
    from studio.scene91 import episode
    clip = tmp_path / 'clip.mp4'
    subprocess.run(['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i', 'color=c=gray:s=540x960:r=30', '-frames:v', '30',
                    '-c:v', 'libx264', '-pix_fmt', 'yuv420p', str(clip)], check=True)
    wav = tmp_path / 'silence.wav'
    subprocess.run(['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i', 'anullsrc=r=48000:cl=stereo', '-t', '1', str(wav)],
                   check=True)
    out = episode.assemble([str(clip)], wav, tmp_path / 'out.mp4', 30)
    assert any('silent' in p for p in out['problems'])
