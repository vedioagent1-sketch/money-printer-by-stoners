"""Dashboard routes onboarding."""


from pathlib import Path
import channel_rules
from onboarding import service, web
from onboarding.store import Store
from studio import platforms as pf, preflight, slots
from . import context as ctx


from typing import Any




class OnboardingRoutes:
    def onboarding(self: Any, parts: Any, body: Any = None) -> Any:
        """Setup page API (onboarding/web.py). Errors come back as {"error": ...} with a real HTTP status."""
        try:
            self.send_json(200, web.get(parts) if body is None else web.post(parts, body))
        except web.ApiError as exc:
            self.send_json(exc.status, {'error': str(exc)})

    def platforms(self: Any, body: Any = None) -> Any:
        """GET/POST /api/platforms: per-platform make / post / copy mode (studio/platforms.py). The running engine reads
        the file on every step, so a change applies to the next video step without a restart."""
        import datetime as _dt
        cfg = ctx.config()                     # the engine's effective configuration
        store, key = Store(cfg.root), channel_rules.active_key(cfg.root)
        try:
            if body is not None:
                prod = body.pop('production', None)
                if prod is not None:          # how many are MADE: the active channel plan (Setup) holds these
                    if not key:
                        raise ValueError('set up your channel first (Setup) - the plan holds how many videos are made')
                    service.edit_channel(store, key, {k: int(prod[k]) for k in ('shorts_per_day', 'long_per_week') if k in prod})
                confirm_auto = body.pop('confirm_auto', False) is True    # the owner confirmed automatic posting
                before = pf.load(cfg)
                data = pf.save(cfg, body, confirm_auto=confirm_auto) if body else pf.load(cfg)
                from . import audit
                for name, p in data.items():
                    if p['approve'] != before[name]['approve']:
                        audit.record('platform.mode', platform=name, mode=p['approve'],
                                     confirmed=str(confirm_auto) if p['approve'] == 'auto' else '')
                if body:
                    audit.record('platform.settings', changed=','.join(sorted(n for n in data if data[n] != before[n])))
            else:
                data = pf.load(cfg)
        except pf.NeedsConfirmation as exc:
            return self.send_json(400, {'error': str(exc), 'needs_confirmation': True})
        except (ValueError, TypeError) as exc:
            return self.send_json(400, {'error': str(exc)})
        plan = store.channel(key) if key else None
        now = _dt.datetime.now()
        yt, tk = data['youtube'], data['tiktok']
        queue = {'youtube': {'shorts': slots.queue(slots.youtube_booked(cfg.root, 'short'), now, yt['shorts_per_day']),
                             'long': slots.queue(slots.youtube_booked(cfg.root, 'long'), now, yt['long_per_day'])},
                 'tiktok': slots.queue(slots.tiktok_booked(cfg.tiktok_root), now, tk['per_day'])}
        self.send_json(200, {'platforms': data, 'modes': list(pf.MODES), 'langs': pf.LANGS, 'labels': pf.LABELS,
                             'main': pf.MAIN, 'summary': pf.summary(cfg), 'caps': pf.POST_CAPS, 'queue': queue,
                             'production': {'plan': key, 'name': getattr(plan, 'name', '') or getattr(plan, 'niche', ''),
                                            'shorts_per_day': plan.shorts_per_day if plan else 5,
                                            'long_per_week': plan.long_per_week if plan else 7,
                                            'max_shorts': channel_rules.MAX_SHORTS,
                                            'max_long_per_week': channel_rules.MAX_LONG_PER_WEEK},
                             'tiktok_paused': bool(cfg.tiktok_flag) and not Path(cfg.tiktok_flag).exists(),
                             'stopped': preflight.stopped(cfg)})
