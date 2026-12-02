"""One-time setup of everything the factory needs that is not code: AI models, ffmpeg and fonts.

    python install_assets.py            download what is missing, verify every file, write settings.json
    python install_assets.py --check    only report what is there / missing (nothing is downloaded)
    python install_assets.py --only fonts,ffmpeg    install just these items (the automatic tests use it)

Found in the 22 Nov sandbox install (a fresh clone set up exactly as the guide says): the code worked, but a new
user had no way to get the speech-to-text, picture-matching, depth, cut-out and face models, ffmpeg or the caption
font - the original installation had them placed by hand. Every item comes from its official open-source home and
is checked against the SHA-256 of the copy the factory was built and tested with, so a changed or broken download is
refused, never used. Nothing personal is downloaded or sent anywhere.
"""
from __future__ import annotations

import hashlib
import json
import shutil
import sys
import tempfile
import urllib.request
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent                    # work/agency_management
PROJECT = HERE.parents[1]
PIPE = PROJECT / 'work' / 'comic_pipeline'
MODELS = PIPE / 'models'
FONTS = PIPE / 'fonts'
TOOLS = PIPE / 'tools'
SETTINGS = PROJECT / 'plugins' / 'video-factory' / 'settings.json'
WINDOWS = sys.platform == 'win32'
HF = 'https://huggingface.co'
GH = 'https://github.com'
CHATTERBOX_REV = '5bb1f6ee58e50c3b8d408bc82a6d3740c2db6e18'   # ResembleAI/chatterbox commit (26 Nov 2026)

# name -> (what it is for, needed?, files: [(url, destination, sha256)])
ASSETS = {
    'whisper_en': ('word-timed captions (English)', True, [
        (f'{HF}/Systran/faster-whisper-small.en/resolve/d1d751a5f8271d482d14ca55d9e2deeebbae577f/{f}',
         MODELS / 'whisper' / 'models--Systran--faster-whisper-small.en' / 'snapshots'
         / 'd1d751a5f8271d482d14ca55d9e2deeebbae577f' / f, h)
        for f, h in (('model.bin', '62b2a45b05ee59acb4a5341b33ee35e041395d378d418a18acfe4c9e768ee37a'),
                     ('config.json', None), ('tokenizer.json', None), ('vocabulary.txt', None))]),
    'whisper_multi': ('word-timed captions (other languages, e.g. German TikTok)', True, [
        (f'{HF}/Systran/faster-whisper-small/resolve/536b0662742c02347bc0e980a01041f333bce120/{f}',
         MODELS / 'whisper' / 'models--Systran--faster-whisper-small' / 'snapshots'
         / '536b0662742c02347bc0e980a01041f333bce120' / f, h)
        for f, h in (('model.bin', '3e305921506d8872816023e4c273e75d2419fb89b24da97b4fe7bce14170d671'),
                     ('config.json', None), ('tokenizer.json', None), ('vocabulary.txt', None))]),
    'siglip2': ('matching every picture to its sentence', True, [
        (f'{HF}/google/siglip2-base-patch16-224/resolve/main/{f}', MODELS / 'siglip2_base' / f, h)
        for f, h in (('model.safetensors', '612923381c76ec5a9bed335d1c48827e3f2e506ac31b044b63b2031fadee6a0b'),
                     ('config.json', None), ('preprocessor_config.json', None), ('special_tokens_map.json', None),
                     ('tokenizer.json', None), ('tokenizer.model', None), ('tokenizer_config.json', None))]),
    'depth': ('2.5D depth move on the opening shot', True, [
        (f'{HF}/onnx-community/depth-anything-v2-small/resolve/main/onnx/model.onnx',
         MODELS / 'depth_anything_v2_small' / 'model.onnx', 'afb6a5c28f3b6bf1618c6e43f02073ef9dfdc70e937502d51603e57b0a1df10c')]),
    'cutout': ('finding the main subject of a picture (camera aim, cut-outs)', True, [
        (f'{GH}/danielgatis/rembg/releases/download/v0.0.0/isnet-general-use.onnx',
         MODELS / 'rembg' / 'isnet-general-use.onnx', '60920e99c45464f2ba57bee2ad08c919a52bbf852739e96947fbb4358c0d964a')]),
    'faces': ('face checks (no smeared faces, no 3D warp on faces)', True, [
        (f'{GH}/opencv/opencv_zoo/raw/main/models/face_detection_yunet/face_detection_yunet_2026may.onnx',
         MODELS / 'face_detection_yunet_2026may.onnx', 'ebafce4e3c118d6554634be5c27ab333b4c047a9a8c3faf1d7cf93101c22f0f0'),
        (f'{HF}/deepghs/anime_face_detection/resolve/main/face_detect_v1.4_s/model.onnx',
         MODELS / 'anime_face' / 'face_detect_v1.4_s' / 'model.onnx',
         '403b5bc93b6ff789b7d183418df4a1364049bac00c24acd927604a7ff6891483')]),
    # The files chatterbox-tts 0.1.3 loads (ChatterboxMultilingualTTS.from_local). 0.1.3 is pinned in requirements.txt:
    # 0.1.4-0.1.6 need numpy<1.26 (no Python 3.12 build) and load other files (t3_mtl23ls_v2 + grapheme table).
    'voice_multi': ('free local voice for other languages (German TikTok)', False, [
        (f'{HF}/ResembleAI/chatterbox/resolve/{CHATTERBOX_REV}/{f}', MODELS / 'chatterbox_mtl' / f, h)
        for f, h in (('t3_23lang.safetensors', '5b2194350053f9fc01544e614d923f1e5c8cd785ba596acc142d3d1d8614908c'),
                     ('s3gen.pt', '9b9ff07e60b20c136e2b1b3d7563a24604e8d2c4c267888d1ee929dd0151d2a3'),
                     ('ve.pt', '4b16d836bc598509860f6fa068165a8bb5e9ac84f05582dfcf278a5a372879f1'),
                     ('conds.pt', '6552d70568833628ba019c6b03459e77fe71ca197d5c560cef9411bee9d87f4e'),
                     ('mtl_tokenizer.json', 'e7f9364e2c279b2de19f417a83624d9887532a56daec2ddddac470cc71693253'),
                     ('Cangjie5_TC.json', '7073fd9de919443ae88e0bd2449917a65fe54898a4413ed1edcc4b67f28bce8c'))]),
    # Phase 8.10b voice presets 3-5 (sections/setup/presets.py). Kokoro v1.0 from the kokoro-onnx release (same size
    # and SHA-256 as the copy the presets were measured with); Piper cori from rhasspy/piper-voices at a fixed commit
    # (Hugging Face reports the same SHA-256). English only; both run on the CPU in well under real time.
    'voice_kokoro': ('voice presets 3 and 4 (Kokoro, English)', False, [
        (f'{GH}/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/{f}', MODELS / 'kokoro' / f, h)
        for f, h in (('kokoro-v1.0.onnx', '7d5df8ecf7d4b1878015a32686053fd0eebe2bc377234608764cc0ef3636a6c5'),
                     ('voices-v1.0.bin', 'bca610b8308e8d99f32e6fe4197e7ec01679264efed0cac9140fe9c29f1fbf7d'))]),
    'voice_piper': ('voice preset 5 (Piper British female, English)', False, [
        (f'{HF}/rhasspy/piper-voices/resolve/5ec43b186ef915a195d3ddbcfd9916e76c503c3f/en/en_GB/cori/high/{f}',
         MODELS / 'piper' / f, h)
        for f, h in (('en_GB-cori-high.onnx', '470b4dd634c98f8a4850d7626ffc3dfc90774628eeef6605a6dd8f88f30a5903'),
                     ('en_GB-cori-high.onnx.json', '9e7fb5b5671612c22f3c81cbe46c1ae87b031a4632bcb509e499dad6f1e2adec'))]),
    'mapdata': ('country outlines for map graphics (Natural Earth, public domain)', True, [
        ('https://raw.githubusercontent.com/nvkelso/natural-earth-vector/9380cca83db5f9aef52d5e762765100745f84b27/'
         'geojson/ne_50m_admin_0_countries.geojson', PROJECT / 'work' / 'mapdata' / 'ne_50m_admin_0_countries.geojson',
         '3e458fc036ad0a66411f2c1e6cac49c5d7bfb81cb1123bc513b22511a2b7fdeb')]),
    'fonts': ('caption and title fonts (SIL Open Font License)', True, [
        ('https://raw.githubusercontent.com/google/fonts/main/ofl/anton/Anton-Regular.ttf', FONTS / 'Anton-Regular.ttf',
         'a4ba3a92350ebb031da0cb47630ac49eb265082ca1bc0450442f4a83ab947cab'),
        ('https://raw.githubusercontent.com/google/fonts/main/ofl/anton/OFL.txt', FONTS / 'Anton-OFL.txt', None),
        ('https://raw.githubusercontent.com/notofonts/noto-fonts/main/hinted/ttf/NotoSans/NotoSans-Regular.ttf',
         FONTS / 'NotoSans-Regular.ttf', 'b85c38ecea8a7cfb39c24e395a4007474fa5a4fc864f6ee33309eb4948d232d5'),
        ('https://raw.githubusercontent.com/notofonts/noto-fonts/main/LICENSE', FONTS / 'OFL.txt', None)]),
}
FFMPEG_ZIP = 'https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip'   # Windows; Mac: brew install ffmpeg


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for block in iter(lambda: f.read(1 << 20), b''):
            h.update(block)
    return h.hexdigest()


def ok(dest: Path, want: str | None) -> bool:
    return dest.is_file() and dest.stat().st_size > 0 and (want is None or sha256(dest) == want)


def fetch(url: str, dest: Path, want: str | None, say=print) -> None:
    """Download to a temp file next to the destination, verify, then move into place (never a half file)."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + '.part')
    req = urllib.request.Request(url, headers={'User-Agent': 'video-factory-installer'})
    with urllib.request.urlopen(req, timeout=60) as r, open(tmp, 'wb') as out:
        total, done, step = int(r.headers.get('Content-Length') or 0), 0, 0
        while block := r.read(1 << 20):
            out.write(block)
            done += len(block)
            if total and done * 10 // total > step:
                step = done * 10 // total
                say(f'    {dest.name}: {done * 100 // total}% of {total / 1e6:.0f} MB')
    if want and sha256(tmp) != want:
        tmp.unlink(missing_ok=True)
        raise RuntimeError(f'{dest.name}: the download does not match the tested file - refused (source changed?)')
    tmp.replace(dest)


def ffmpeg_paths() -> tuple[str | None, str | None]:
    """The bundled ffmpeg (any version folder) or the one on PATH."""
    for exe in sorted(TOOLS.glob('ffmpeg/*/bin/ffmpeg' + ('.exe' if WINDOWS else '')), reverse=True):
        probe = exe.with_name('ffprobe' + exe.suffix)
        if probe.exists():
            return str(exe), str(probe)
    a, b = shutil.which('ffmpeg'), shutil.which('ffprobe')
    return (a, b) if a and b else (None, None)


def install_ffmpeg(say=print) -> None:
    if ffmpeg_paths()[0]:
        return
    if not WINDOWS:
        raise RuntimeError('ffmpeg is missing: install it with "brew install ffmpeg" (Mac) or your package manager')
    with tempfile.TemporaryDirectory() as tmp:
        z = Path(tmp) / 'ffmpeg.zip'
        say('  ffmpeg: downloading the official Windows build (gyan.dev)')
        fetch(FFMPEG_ZIP, z, None, say)
        want = urllib.request.urlopen(FFMPEG_ZIP + '.sha256', timeout=30).read().decode().split()[0].lower()
        if sha256(z) != want:
            raise RuntimeError('ffmpeg download does not match its published checksum - refused')
        with zipfile.ZipFile(z) as zf:
            zf.extractall(TOOLS / 'ffmpeg')


def write_settings(say=print) -> dict:
    """Fill settings.json with the paths found here; personal keys the owner typed are never touched."""
    try:
        cur = json.loads(SETTINGS.read_text(encoding='utf-8-sig'))
    except (OSError, ValueError):
        cur = {}
    ff, fp = ffmpeg_paths()
    venv = PIPE / '.venv' / ('Scripts/python.exe' if WINDOWS else 'bin/python')
    found = {'workspace': PROJECT, 'ffmpeg': ff, 'ffprobe': fp, 'font': FONTS / 'Anton-Regular.ttf',
             'python_media': venv if venv.exists() else None,
             'whisper_model': ASSETS['whisper_en'][2][0][1].parent, 'whisper_model_multi': ASSETS['whisper_multi'][2][0][1].parent}
    for k, v in found.items():
        placeholder = 'path/to' in str(cur.get(k, '')) or not cur.get(k) or not Path(str(cur.get(k))).exists()
        if v and placeholder:
            cur[k] = str(v).replace('\\', '/')
    for k in ('pixabay_key', 'pexels_key'):
        cur.setdefault(k, '')
    SETTINGS.parent.mkdir(parents=True, exist_ok=True)
    SETTINGS.write_text(json.dumps(cur, indent=4), encoding='utf-8')
    return cur


def status() -> list[tuple[str, str, bool, bool]]:
    """[(name, purpose, needed, present)] - presence means every file is there (checksums checked on install)."""
    rows = [(n, what, need, all(d.is_file() and d.stat().st_size > 0 for _, d, _ in files))
            for n, (what, need, files) in ASSETS.items()]
    rows.append(('ffmpeg', 'video encoding', True, bool(ffmpeg_paths()[0])))
    return rows


def main(argv: list[str]) -> int:
    if '--check' in argv:
        for n, what, need, have in status():
            print(f"{'OK ' if have else 'NO '} {n:<14} {what}{'' if need else ' (optional)'}")
        return 0 if all(have for _, _, need, have in status() if need) else 1
    only = set(argv[argv.index('--only') + 1].split(',')) if '--only' in argv[:-1] else None
    unknown = (only or set()) - set(ASSETS) - {'ffmpeg'}
    if unknown:
        print('unknown item(s): ' + ', '.join(sorted(unknown)) + ' - choose from: ' + ', '.join([*ASSETS, 'ffmpeg']))
        return 2
    failed = []
    for name, (what, need, files) in ASSETS.items():
        if only is not None and name not in only:
            continue
        todo = [(u, d, h) for u, d, h in files if not ok(d, h)]
        if not todo:
            print(f'OK  {name}: {what}')
            continue
        print(f'..  {name}: {what} ({len(todo)} file(s))')
        try:
            for u, d, h in todo:
                fetch(u, d, h)
            print(f'OK  {name}')
        except Exception as e:
            print(f'NO  {name}: {e}')
            if need:
                failed.append(name)
    try:
        if only is not None and 'ffmpeg' not in only:
            raise LookupError('skipped')
        install_ffmpeg()
        print('OK  ffmpeg')
    except LookupError:
        pass
    except Exception as e:
        print(f'NO  ffmpeg: {e}')
        failed.append('ffmpeg')
    s = write_settings()
    print(f'settings.json written ({SETTINGS})' + ('' if s.get('pixabay_key') else
          ' - add your free Pixabay key (pixabay.com/api/docs) for stock footage'))
    if failed:
        print('Not installed: ' + ', '.join(failed) + ' - run again (finished downloads are kept)')
    return 1 if failed else 0


if __name__ == '__main__':
    raise SystemExit(main(sys.argv[1:]))
