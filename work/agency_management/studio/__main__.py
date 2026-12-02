"""python -m studio <command>   (run from work/agency_management)

  sections check <video_dir>   inspect section artifacts without starting work
  capabilities [--benchmark] [--json]
                               what this computer can do (read-only); --benchmark runs short local test encodes
  status                       write + print STATUS.md (reads state.json files, starts nothing)
  run [--once]                 the loop (or one tick)
  retry <video>                give a failed video's stage fresh tries
  order "<topic>" [N] [--no-post] [--long] [--seconds S] [--style X] [--look Y] [--profile documentary_v2 [--daily] | comic_story_v1]
                               special videos on a topic (YouTube only, max 3 posted a day). Short 20-175 s,
                               long 180-900 s; styles/looks: see daily_writer.EXTRA_STYLES / LOOKS
  clean [--yes] [--days 7]     list (or delete) video files released N+ days ago - only once YouTube confirms
                               the video is public (a scheduled or unconfirmed upload keeps its master)
  release <video> [--found ID | --none] [--override "why"] [--approve | --reject "why" | --revoke] [--replace "why"]
                               show a video's release record; resolve an upload whose outcome is unknown;
                               release an editorial hold for the current export (Setup channels); approve or
                               reject this exact release, or withdraw that decision; approve a replacement export
  publishing [stop ["why"] | resume]
                               emergency stop for ALL posting (both modes, every platform), or resume it
  listen <video_dir> [--export] [<segment> <term> ok|wrong ["note"]]
                               documentary_v2 pronunciation check by the owner: list the terms to listen to (with
                               times; --export writes one WAV per segment), or record the verdict for that exact take
  migrate [--write]            show (or write) state.json for folders the old factory made
  --config <file>              e.g. studio/shadow.json (default studio/studio.json)
"""
import datetime as dt
import sys
import time
from pathlib import Path

from . import config, migrate, runner, stages
from .state import read_json, write_json


def _opt(argv, name, default=None):
    if name in argv:
        i = argv.index(name)
        val = argv[i + 1]
        del argv[i:i + 2]
        return val
    return default


def main(argv):
    argv = list(argv)
    if argv[:2] == ['sections', 'check']:
        if len(argv) != 3:
            raise SystemExit('Use: python -m studio sections check <video_dir>')
        from sections.cli import check
        raise SystemExit(check(Path(argv[2])))
    if argv[:1] == ['capabilities']:
        import json as _json
        from sections.platform import capabilities
        result = capabilities.scan(Path(__file__).resolve().parents[3], benchmark='--benchmark' in argv)
        print(_json.dumps(result, indent=1) if '--json' in argv else capabilities.report(result))
        raise SystemExit(0)
    cfg = config.load(_opt(argv, '--config'))
    cmd = argv[0] if argv else 'status'
    if cmd == 'status':
        r = runner.Runner(cfg)
        r.board(r.existing())
        print((cfg.root / 'STATUS.md').read_text(encoding='utf-8'))
    elif cmd == 'run':
        runner.Runner(cfg).loop(once='--once' in argv)
    elif cmd == 'retry':
        v = runner.retry(cfg, argv[1])
        print('will retry', v.id)
    elif cmd == 'order':
        secs, style, look = _opt(argv, '--seconds'), _opt(argv, '--style', 'auto'), _opt(argv, '--look')
        prof = _opt(argv, '--profile')
        fmt = 'long' if '--long' in argv else 'short'
        a = [x for x in argv[1:] if x not in ('--no-post', '--long', '--daily')]
        if '--daily' in argv and not prof:
            raise SystemExit('--daily is only for --profile documentary_v2 orders')
        print('\n'.join(stages.order(cfg, a[0], int(a[1]) if len(a) > 1 else (1 if fmt == 'long' else 2), post='--no-post' not in argv,
                                     fmt=fmt, seconds=int(secs) if secs else None, style=style, look=look, profile=prof,
                                     daily='--daily' in argv)))
    elif cmd == 'release':
        from . import release
        folder = next((f for f in list(cfg.daily.glob(f'*/{argv[1]}')) + list(cfg.extra.glob(f'*/{argv[1]}'))
                       + [Path(cfg.tiktok_root) / argv[1]] if f.is_dir()), None)
        if folder is None:
            raise SystemExit(f'no video folder named {argv[1]}')
        found, why, replace = _opt(argv, '--found'), _opt(argv, '--override'), _opt(argv, '--replace')
        if found or '--none' in argv:
            release.reconcile(folder, found, owner_confirmed_absent='--none' in argv)
        from . import preflight
        where = 'tiktok' if folder.parent == Path(cfg.tiktok_root) else 'youtube'
        if '--approve' in argv:
            preflight.approve(folder, where)
            print(f'approved for {where}: this exact video, title, text and account (any change needs a new approval)')
        if '--reject' in argv:
            preflight.reject(folder, where, _opt(argv, '--reject') or '')
            print(f'rejected for {where}: not posted in either mode until you revoke it')
        if '--revoke' in argv:
            print('decision withdrawn' if preflight.revoke(folder, where) else 'there was no decision to withdraw')
        rec = preflight.decision(folder, where)
        print(f"owner decision for {where}: {rec.get('decision') or 'none'}"
              + (f" ({preflight.approval_problem(folder, where)})" if rec.get('decision') == 'approved'
                 and not preflight.approved(folder, where) else ''))
        if replace:
            release.allow_replacement(folder, folder / 'video.mp4', replace)
            print('replacement approved for this exact export (remove the old upload first)')
        if why:
            from . import editorial
            editorial.override(folder, folder / 'video.mp4', why)
            print('editorial hold released for this exact export')
        print(folder.name + ':', release.summary(folder))
    elif cmd == 'publishing':
        from . import preflight
        action = argv[1] if len(argv) > 1 else ''
        if action == 'stop':
            preflight.stop(cfg, ' '.join(a for a in argv[2:] if not a.startswith('--')))
        elif action == 'resume':
            preflight.resume(cfg)
        elif action:
            raise SystemExit('python -m studio publishing [stop ["why"] | resume]')
        rec = preflight.stopped(cfg)
        print('publishing STOPPED' + (f" since {rec.get('at', '?')}: {rec.get('reason') or 'no reason given'}" if rec else '')
              if rec else 'publishing allowed (each platform\'s own setting applies)')
    elif cmd == 'clean':
        from . import release
        days = float(_opt(argv, '--days', 7))
        cut = time.time() - days * 86400
        pubs = list(cfg.daily.glob('*/*/published.json')) + list(Path(cfg.tiktok_root).glob('*/tiktok.json'))

        def verified(folder):        # the master is kept until the release is proven public, not merely scheduled
            if (folder / 'tiktok.json').exists():
                return True          # TikTok copies are re-made from the English master, which is protected
            if not (folder / release.FILE).exists():
                vid = (read_json(folder / 'published.json') or {}).get('video_id')
                return bool(vid) and release.oembed_public(vid)
            return release.verify_public(folder).get('state') == 'public'
        old = [p.parent / 'video.mp4' for p in pubs if p.stat().st_mtime < cut and (p.parent / 'video.mp4').exists()
               and verified(p.parent)]
        for v in old:
            print(('deleted ' if '--yes' in argv else 'would delete ') + str(v))
            if '--yes' in argv:
                v.unlink()
        print(f'{len(old)} files ({sum(v.stat().st_size for v in old if v.exists()) / 1e9:.1f} GB left)' if old else 'nothing to clean')
    elif cmd == 'compare':
        from .compare import compare
        print(compare(cfg, argv[1]))
    elif cmd == 'listen':
        from .listen import listen
        print(listen(Path(argv[1]), argv[2:]))
    elif cmd == 'migrate':
        r = runner.Runner(cfg)
        posted = {p.get('id') for p in (read_json(Path(cfg.tiktok_root) / 'posted.json', []) or [])}
        n = 0
        for d in sorted(cfg.daily.glob('20*')) + sorted(cfg.extra.glob('20*')):
            for job in sorted((d / 'jobs').glob('*.json')):
                f = d / job.stem
                if (f / 'state.json').exists():
                    continue
                st = migrate.infer(f, 'youtube', r.pipes['youtube'], posted)
                print(f.relative_to(cfg.root), {k: v['status'] for k, v in st.items()})
                n += 1
                if '--write' in argv:
                    from .state import create
                    v = create(f, 'youtube', r.pipes['youtube'], job=str(job), extra=d.parent == cfg.extra)
                    v.update(lambda s: s.update(stages=st, note='migrated from the old factory'))
        print(f'{n} folders', '(written)' if '--write' in argv else '(dry run - add --write, with the owner\'s OK)')
    else:
        print(__doc__)


if __name__ == '__main__':
    main(sys.argv[1:])
