"""Optional mechanic (off by default: switches.mechanic). After a stage used all its tries, one cheap Claude call
(Haiku, low effort, read-only tools) reads the error and the log and writes reports/mechanic-<stage>.md with the
likely cause and a fix proposal. It changes nothing: live code is only changed with the owner's OK. The stage
then gets one more try with the notes. Nothing is published without passing its checks."""
import subprocess

from . import legacy


def advise(cfg, video, stage, error):
    log = video.dir / 'reports' / f"{stage['id']}.log"
    tail = log.read_text(encoding='utf-8', errors='replace')[-3000:] if log.exists() else ''
    prompt = (f"A stage of our video factory keeps failing. Stage: {stage['id']} (step {stage['step']}). Video folder: {video.dir}\n"
              f"Last error:\n{error[:2500]}\n\nEnd of its log:\n{tail}\n\n"
              f"Read the code it calls ({legacy.AGENCY}, {legacy.HELPERS}) if useful. "
              "Reply in under 200 words: 1) likely cause, 2) the smallest fix (file + change), 3) whether a retry can pass "
              "without a code change. Do not edit anything.")
    from sections.platform.paths import add_import_paths
    add_import_paths()
    from platform_paths import binaries
    m = cfg.mechanic or {}
    cmd = [binaries()['claude'], '-p', '--model', m.get('model', 'claude-haiku-5-5'), '--effort', m.get('effort', 'low'),
           '--allowedTools', 'Read', 'Grep', 'Glob', '--output-format', 'text']
    shim = legacy._UsageShim(subprocess)
    legacy.CONTEXT.update(video=video.id, stage=f"mechanic-{stage['id']}")
    try:
        p = shim.run(cmd, input=prompt, capture_output=True, text=True, encoding='utf-8', timeout=15 * 60, cwd=str(legacy.AGENCY))
        note = (p.stdout or p.stderr or '').strip() or 'no answer'
    except Exception as e:
        note = f'mechanic could not run: {e}'
    video.report(f"mechanic-{stage['id']}", f"# Mechanic notes - {video.id} / {stage['id']}\n\n{note}\n")
    return note
