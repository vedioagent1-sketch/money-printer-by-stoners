"""Entry points of the opt-in documentary_v2 pipelines (Phase 8). A stage whose phase is not implemented yet holds
the video with a clear reason (fail closed): a v2 job never silently runs legacy creative logic."""

from pathlib import Path

from sections.engine.context import Hold
from sections.setup import profile
from studio.state import read_json, write_json


def snapshot(ctx):
    """The video's profile snapshot; holds a missing/changed snapshot or a non-factual topic."""
    try:
        snap = profile.load(ctx.dir)
    except ValueError as exc:
        raise Hold(f'creative profile: {exc}') from exc
    if not snap:
        raise Hold('documentary_v2 stage without a creative_profile.json snapshot')
    kind = snap['payload'].get('topic_kind')
    if kind != 'factual':
        raise Hold(f'documentary_v2 needs a factual topic; this job was classified "{kind}"')
    return snap


def require_lock(ctx, *, repairing_stage=""):
    from sections.writing import editorial_v2
    why = editorial_v2.lock_problem(ctx.dir, diagnostic_ok=True, repairing_stage=repairing_stage)     # production stages only; never package/release
    if why:
        raise Hold(f'editorial lock: {why} - run the editorial review again')


def _pending(phase, what):
    def step(ctx):
        snapshot(ctx)
        raise Hold(f'documentary_v2 {what} is not implemented yet (Phase {phase})')
    step.__name__ = what
    return step


def legacy_facts(result):
    """factcheck.json in the shape the facts gate and legacy readers know, plus the v2 claim records."""
    claims = []
    for c in result.get('claims') or []:
        src = next((s.get('url') for s in c.get('sources') or [] if isinstance(s, dict) and s.get('url')), '')
        claims.append({**c, 'verified': c.get('status') == 'verified', 'source': src})
    return {'claims': claims, 'script': result.get('script'), 'changed': result.get('changes', []),
            'prompt_revision': result.get('prompt_revision'), 'problems': result.get('problems', []), 'schema_version': 2}


def factcheck(ctx):
    snapshot(ctx)
    from sections.facts import factcheck_v2
    job = ctx.job()
    res = factcheck_v2.check(job)
    if res['problems']:
        # keep the checker's full answer: the owner (and the next run) can see WHY a claim was not verified
        write_json(ctx.dir / 'factcheck_held.json', res)
        raise Hold('fact check: ' + '; '.join(res['problems'])[:500] + ' - details in factcheck_held.json')
    (ctx.dir / 'factcheck_held.json').unlink(missing_ok=True)
    facts = legacy_facts(res)
    pro = {**job, 'script': res['script'], 'title': res['title'], 'hook_text': res['hook_text'], 'claims': facts['claims'],
           'fact_changes': res.get('changes', [])}
    write_json(ctx.dir / 'factcheck.json', facts)
    write_json(ctx.dir / 'pro_job.json', pro)
    verified = sum(1 for c in facts['claims'] if c['verified'])
    return f"{len(facts['claims'])} claims, {verified} verified, {len(res.get('changes') or [])} corrections"


def _english(ctx):
    """The English video this copy is made from, once its script is locked and its pictures are decided."""
    from sections.tiktok.run import english_dir
    from studio.resources import Wait
    en = english_dir(ctx)
    if not en or not en.exists():
        raise Hold(f'English video for {ctx.dir.name} not found')
    st = read_json(en / 'state.json') or {}
    locked = (st.get('stages', {}).get('visuals') or {}).get('status') == 'done'
    # an English video held AFTER its script and pictures were locked (voice, render, review, waiting for the owner's
    # listening) does not block its German copy: the copy has its own voice and review, and a later English script
    # change is caught by the script-hash check ("adapt again"). Held before that point, there is nothing to adapt.
    if st.get('status') == 'failed' and not locked:
        raise Hold(f'English video {en.name} failed before its script and pictures were locked - no German copy')
    if not locked:
        raise Wait(f'English video {en.name}: script and pictures not locked yet')
    return en


def translate(ctx):
    """Phase 8.6: independent German adaptation of the locked, corrected English script (beat/claim map)."""
    snap = snapshot(ctx)
    from sections.tiktok import adapt_v2
    en = _english(ctx)
    en_pro, en_beats, en_ed = (read_json(en / 'pro_job.json'), read_json(en / 'beats.json'), read_json(en / 'editorial.json'))
    try:
        src = adapt_v2.english_source(en_pro or {}, (en_beats or {}).get('beats') or [], en_ed or {})
    except ValueError as exc:
        raise Hold(f'German adaptation: {exc}') from exc
    seconds = tuple(int(x) for x in snap['payload']['target_seconds'])
    d = adapt_v2.adapt(src, seconds)
    pro, beats, loc = adapt_v2.build(ctx.dir.name, src, d, en_pro.get('claims') or [], inherit=en_pro)
    loc['english_video'] = str(en)
    write_json(ctx.dir / 'pro_job.json', pro)
    write_json(ctx.dir / 'beats_draft.json', beats)
    write_json(ctx.dir / adapt_v2.FILE, loc)
    write_json(ctx.dir / 'factcheck.json', read_json(en / 'factcheck.json'))      # same verified claim records
    if loc['new_facts']:
        raise Hold('German adaptation adds facts that must be verified first: ' + '; '.join(map(str, loc['new_facts']))[:400])
    return f"{len(beats['beats'])} German beats from {len(src['beats'])} English beats, {len(pro['script'].split())} words"


AI_CALLS_PER_ATTEMPT = 60   # AI calls of one video since the last operator input; beyond this the editorial review holds


def _ai_budget_problem(ctx, video_id):
    """Phase 8.10c AI usage budget (usage.jsonl of the studio): never an endless editorial loop. It counts from the
    last operator input (a new draft or angle is a recorded decision, editorial_guard.last_operator_input)."""
    from sections.writing import editorial_guard
    since = editorial_guard.last_operator_input(getattr(ctx, 'dir', None))
    studio_dir = getattr(getattr(ctx, 'cfg', None), 'studio_dir', None)
    f = Path(studio_dir) / 'usage.jsonl' if studio_dir else None
    if not f or not f.exists() or not video_id:
        return None
    import json as _json
    n = 0
    with open(f, encoding='utf-8') as fh:
        for line in fh:
            if f'"video": "{video_id}"' not in line:
                continue
            try:
                at = str(_json.loads(line).get('at') or '')
            except ValueError:
                continue
            if since is None or at >= since:
                n += 1
    if n >= AI_CALLS_PER_ATTEMPT:
        return (f'AI usage budget used ({n} of {AI_CALLS_PER_ATTEMPT} calls for {video_id} since the last operator '
                'input) - recovery: ai_budget; an operator decides (simplify the angle, new topic or diagnostic render)')
    return None


def editorial(ctx):
    snap = snapshot(ctx)
    if snap.get('locale') == 'de' and (ctx.dir / 'localization.json').exists():
        return _editorial_de(ctx, snap)
    from sections.facts import factcheck_v2
    from sections.writing import editorial_v2
    pro = read_json(ctx.dir / 'pro_job.json')
    if not pro:
        raise Hold('editorial review without a fact-checked production job')

    def recheck(candidate):
        res = factcheck_v2.check(candidate)
        res['claims'] = legacy_facts(res)['claims']
        return res
    from sections.writing import editorial_guard
    wording = editorial_guard.wording_problems(pro, {k: pro.get(k) for k in ('rejected_wording', 'required_wording')})
    if wording:                    # caught before any AI is asked (the fact check may have changed title or hook)
        raise Hold('editorial: ' + '; '.join(wording)[:400])
    from sections.writing import editorial_exception
    if editorial_exception.authorized(ctx.dir):
        held = read_json(ctx.dir / 'editorial_held.json')
        current = editorial_exception.review(ctx.dir)
        beats = pro.get('beats')
        if editorial_v2._beats_ok(beats, pro['script']):
            from sections.common import ask_json
            beats = ask_json(editorial_v2.segment_prompt(pro['script'], pro['claims']),
                             lambda d: editorial_v2._beats_ok((d or {}).get('beats'), pro['script']))['beats']
        selected = next(r for r in reversed(held['rounds']) if r['script'] == pro['script'])
        inputs = {'script_hash': current['script_hash'], 'claims_hash': editorial_v2.claims_digest(pro['claims'])}
        write_json(ctx.dir / editorial_v2.BEATS, {'schema_version': 1, 'job_id': pro['id'], 'inputs': inputs,
                                                  'locale': pro.get('lang', 'en'), 'beats': beats})
        write_json(ctx.dir / editorial_v2.EDITORIAL, {**held, 'decision': 'OWNER_OVERRIDE', 'inputs': inputs,
                                                      'score': selected['score']})
        write_json(ctx.dir / 'pro_job.json', {**pro, 'beats': beats})
        return f"Owner editorial exception recorded. Original score {current['score']}/100."
    if pro.get('editorial_no_rewrite') is True:
        snap = {**snap, 'payload': {**snap['payload'], 'repair_rounds': 0}}
    budget = _ai_budget_problem(ctx, pro.get('id'))
    if budget:
        raise Hold('editorial: ' + budget)
    try:
        final, record, beats = editorial_v2.run(pro, snap, recheck, folder=ctx.dir)
    except editorial_v2.EditorialHold as exc:
        write_json(ctx.dir / 'editorial_held.json', exc.evidence)
        rec = exc.evidence.get('recovery') or {}
        # Phase 8.10c diagnostic production: an operator-marked qualification sample whose best fact-checked candidate
        # has no factual/critical/high defect is rendered for internal creative testing - the HOLD stays recorded
        if pro.get('diagnostic_render') and not pro.get('editorial_no_rewrite') and snap['payload'].get('qualification_sample') and exc.best_pro \
                and rec.get('diagnostic_render_available') and not pro.get('post'):
            dpro, drec, dbeats, marker = editorial_v2.diagnostic_lock(exc.best_pro, exc.evidence)
            write_json(ctx.dir / editorial_v2.DIAGNOSTIC, marker)
            write_json(ctx.dir / 'pro_job.json', dpro)
            facts = read_json(ctx.dir / 'factcheck.json') or {}
            write_json(ctx.dir / 'factcheck.json', {**facts, 'claims': dpro['claims'], 'script': dpro['script']})
            write_json(ctx.dir / editorial_v2.EDITORIAL, drec)
            write_json(ctx.dir / editorial_v2.BEATS, dbeats)
            return (f"editorial HELD at {marker['editorial_score']}/100 - DIAGNOSTIC render for internal creative testing "
                    'only (never packaged, approved or published); details in editorial_held.json')
        raise Hold('editorial: ' + str(exc).removeprefix('HOLD: ') + ' - details in editorial_held.json') from exc
    except ValueError as exc:
        if str(exc).startswith('HOLD:'):
            raise Hold('editorial: ' + str(exc)[5:].strip()) from exc
        raise
    if final.get('script') != pro.get('script'):
        facts = read_json(ctx.dir / 'factcheck.json') or {}
        write_json(ctx.dir / 'factcheck.json', {**facts, 'claims': final['claims'], 'script': final['script'],
                                                'changed': final.get('fact_changes', facts.get('changed', []))})
    write_json(ctx.dir / 'pro_job.json', final)
    write_json(ctx.dir / editorial_v2.EDITORIAL, record)
    write_json(ctx.dir / editorial_v2.BEATS, beats)
    s = record['score']
    return f"editorial PASS {s['total']}/100 after {len(record['rounds']) - 1} revision(s); {len(beats['beats'])} beats"




def plan(ctx):
    snap = snapshot(ctx)
    require_lock(ctx)
    from sections.planning import director
    pro, beats, ed = read_json(ctx.dir / 'pro_job.json'), read_json(ctx.dir / 'beats.json'), read_json(ctx.dir / 'editorial.json')
    old = read_json(ctx.dir / 'asset_decisions.json') or {}
    rejected = sorted({c.get('page_url') or c.get('file') for r in old.get('shots') or [] for c in r.get('candidates') or []
                       if (c.get('critic') or {}).get('verdict') == 'reject'})
    inv = _inventory(ctx, pro, beats['beats'], snap)
    from studio.pro import visual_inventory
    p = director.make(pro, beats['beats'], snap, ed['inputs']['script_hash'], rejected,
                      failed=failed_shots(old, read_json(ctx.dir / director.FILE) or {}),
                      inventory=visual_inventory.for_director(inv))
    write_json(ctx.dir / director.FILE, p)
    return f"{len(p['shots'])} shots for {len(beats['beats'])} beats; planned statement cards {p['statement_share']:.0%}"


MAX_PLANS = 3        # automatic plans per inventory (a changed script or brief builds a new inventory)


def _inventory(ctx, pro, beats, snap):
    """Phase 8.10c visual feasibility research before the storyboard: the verified asset inventory (cached archive
    searches, no download, no AI), a bounded number of plans per inventory, and early rejection of a story the archives
    cannot illustrate."""
    from onboarding import archive
    from studio.pro import recipe_sources, visual_inventory as vi
    h = vi.seed_hash(pro, beats)
    inv = vi.load(ctx.dir)
    if not inv or inv.get('seed_hash') != h or inv.get('revision') != vi.REVISION:
        cache = recipe_sources._cache()
        space = archive.is_space_topic(f"{pro.get('title') or ''} {pro.get('subject') or ''}")
        inv = vi.build(pro, beats, lambda p, q, n: recipe_sources._search(cache, p, q, n), space)
        inv['plan_attempts'] = 0
    inv['plan_attempts'] = int(inv.get('plan_attempts') or 0) + 1
    write_json(ctx.dir / vi.FILE, inv)
    if inv['plan_attempts'] > MAX_PLANS:
        raise Hold(f'visual planning: {MAX_PLANS} plans were made from this asset inventory - an operator decides '
                   '(different angle, new topic or owner media); details in visual_inventory.json')
    problem = vi.coverage_problem(inv, beats, snap['payload'].get('graphic_share_max', 0.3))
    if problem:
        raise Hold(f'visual feasibility: {problem} - recovery: simplify the angle or choose a new topic '
                   '(visual_inventory.json lists every asset found)')
    return inv


def failed_shots(decisions, plan):
    """Phase 8.10c: the shots of the last plan that stayed empty, what they asked for and the reviewer's reasons - so
    the next plan does not ask the archives for the same impossible picture again."""
    asked = {s.get('shot_id'): s for s in plan.get('shots') or [] if isinstance(s, dict)}
    accepted = [str(r.get('selected', {}).get('title') or '')[:80] for r in decisions.get('shots') or []
                if isinstance(r.get('selected'), dict)]
    out = []
    for r in decisions.get('shots') or []:
        if r.get('selected') or (r.get('fallback') or {}).get('kind') == 'graphic':
            continue
        shot = asked.get(r.get('shot_id')) or {}
        why = [str((c.get('critic') or {}).get('reason') or '')[:160] for c in r.get('candidates') or []
               if (c.get('critic') or {}).get('verdict') == 'reject'][:3]
        out.append({'shot_id': r.get('shot_id'), 'role': shot.get('role'), 'query': str(shot.get('query') or '')[:160],
                    'must_show': str(shot.get('must_show') or '')[:200], 'searched_candidates': len(r.get('candidates') or []),
                    'why_refused': why, 'accepted_elsewhere': [a for a in accepted if a][:6]})
    return out


def _rank(ff):
    def rank(shot, kept):
        from PIL import Image
        from studio.pro import match
        pos = [str(shot.get('must_show') or shot.get('subject') or ''), str(shot.get('subject') or '')]
        neg = [str(x) for x in shot.get('must_not_show') or []]
        for rec in kept:
            try:
                if rec['path'].lower().endswith(('.jpg', '.jpeg', '.png', '.webp')):
                    with Image.open(rec['path']) as im:
                        sc = match.score([im.convert('RGB')], pos, neg)[0]
                else:
                    fr = match.clip_frames(rec['path'], ff) or []
                    got = match.score(fr, pos, neg) if fr else []
                    sc = {'pos': sum(x['pos'] for x in got) / len(got), 'neg': max(x['neg'] for x in got),
                          'ok': all(x['ok'] for x in got)} if got else {'pos': 0, 'neg': 1, 'ok': False}
            except Exception as exc:     # an unreadable candidate is ranked last, never selected silently
                sc = {'pos': 0, 'neg': 1, 'ok': False, 'error': str(exc)[:80]}
            rec['scores'] = {k: (round(float(v), 4) if isinstance(v, (int, float)) and not isinstance(v, bool) else v) for k, v in sc.items()}
        kept.sort(key=lambda r: (not r['scores'].get('ok'), -(r['scores'].get('pos', 0) - .5 * max(r['scores'].get('neg', 0), 0))))
        from sections.pictures import assets_v2
        unique, cache = [], {}
        for rec in kept:                 # collapse duplicate families before the critic sees them
            if not any(assets_v2.same_family(rec, u, cache) for u in unique):
                unique.append(rec)
        return unique
    return rank


ARCHIVE_WAIT_MINUTES = 45


def _archives_reachable(ctx, recipe_sources, pro, now=None):
    """An archive that the NETWORK cannot reach makes the picture decisions wait (the engine re-checks every tick) -
    pictures chosen while an archive is down would silently fall back to graphics. Bounded: after 45 minutes the
    stage goes ahead without it and the decisions record which archive was missing."""
    import datetime as _dt

    from onboarding import archive
    from studio.resources import Wait
    now = now or _dt.datetime.now()
    path = ctx.dir / 'archive_wait.json'
    down = recipe_sources.unreachable(archive.is_space_topic(str(pro.get('subject') or pro.get('title') or '')))
    if not down:
        if path.exists():
            path.unlink()
        return {}
    rec = read_json(path) or {}
    first = _dt.datetime.fromisoformat(rec.get('first') or now.isoformat(timespec='seconds'))
    write_json(path, {'first': first.isoformat(timespec='seconds'), 'last': now.isoformat(timespec='seconds'), 'down': down})
    waited = (now - first).total_seconds() / 60
    if waited < ARCHIVE_WAIT_MINUTES:
        raise Wait(f"archive(s) unreachable: {', '.join(down)} - waiting for the network "
                   f"({waited:.0f}/{ARCHIVE_WAIT_MINUTES} min, since {first:%H:%M})")
    recipe_sources.PROVIDER_ERRORS.update({k: f'unreachable for {waited:.0f} min: {v}' for k, v in down.items()})
    return down


def visuals(ctx):
    snapshot(ctx)
    require_lock(ctx, repairing_stage="visuals")
    from sections.pictures import assets_v2
    from sections.platform.paths import add_import_paths
    add_import_paths()
    import comic_video as cv
    from studio.pro import recipe_sources
    pro, plan_ = read_json(ctx.dir / 'pro_job.json'), read_json(ctx.dir / 'directed_plan.json')
    ed = read_json(ctx.dir / 'editorial.json')
    if not plan_ or plan_.get('inputs', {}).get('script_hash') != ed['inputs']['script_hash']:
        raise Hold('the directed plan does not belong to the locked script - plan again')
    beats = {b['id']: b['text'] for b in (read_json(ctx.dir / 'beats.json') or {}).get('beats', [])}

    from studio.pro import visual_inventory
    inv = visual_inventory.load(ctx.dir)
    cache = recipe_sources._cache()

    def planned(shot, folder):
        """Phase 8.10c: the inventory asset the director planned this shot around comes first (cached download)."""
        row, asset = visual_inventory.asset(inv, shot.get('asset_ref'))
        if not row:
            return []
        if row['kind'] == 'film':
            _, clips = recipe_sources.nasa_film({'queries': [row['title']]}, 2, folder / 'film', job=pro)
            return clips
        try:
            return [str(recipe_sources._fetch(cache, asset, folder / 'inventory', f"inventory_{row['id']}"))]
        except (OSError, ValueError) as exc:
            recipe_sources.PROVIDER_ERRORS[f"inventory {row['id']}"] = f'{type(exc).__name__}: {str(exc)[:120]}'
            return []

    def find(shot, folder):
        first = planned(shot, folder)
        rest = _search_find(shot, folder)
        return first + [f for f in rest if f not in first]

    def _search_find(shot, folder):
        reused = reuse_candidates(ctx, shot, folder) if ctx.dir.joinpath('localization.json').exists() else []
        from pathlib import Path
        if shot.get('source') == 'archive' and shot.get('role') == 'authentic_footage':
            # Phase 8.10: real archive film (NASA video library, public domain) - moving footage, not a slideshow;
            # stills of the same subject stay as candidates in case no film matches
            _, clips = recipe_sources.nasa_film({'queries': [shot['query']]}, 3, folder / 'film', job=pro)
            stills, _ = recipe_sources.archives({'still_query': shot['query'], 'text': shot.get('subject') or shot['query']},
                                                4, folder / 'archive', job=pro)
            return reused + clips + stills
        if shot.get('source') == 'archive':          # English picks first, then a fresh search as fallback
            stills, _ = recipe_sources.archives({'still_query': shot['query'], 'text': shot.get('subject') or shot['query']},
                                                8, folder / 'archive', job=pro)
            # same picture twice -> keep one; compare BYTES (file names repeat across shot folders: search_nasa_0.jpg)
            from sections.pictures import provenance as pv
            have = {pv.sha256(Path(r)) for r in reused}
            return reused + [f for f in stills if pv.sha256(Path(f)) not in have]
        if shot.get('source') == 'stock':
            _, clips = recipe_sources.stock({'queries': [shot['query']]}, 3, folder / 'stock', job={'format': 'short'})
            return clips
        return []
    bans = {k: v['reason'] for k, v in (read_json(ctx.dir / 'asset_bans.json') or {}).items()}
    previous = read_json(ctx.dir / assets_v2.FILE) or {}
    missing = set(previous.get('unfilled_beats') or [])
    planned_shots = plan_['shots']
    repair = [s for s in planned_shots if s['beat_id'] in missing]
    if (repair and all(s['source'] == 'graphic' for s in repair)
            and previous.get('inputs') == {'plan_shots': [s['shot_id'] for s in planned_shots],
                                       'script_hash': ed['inputs']['script_hash']}
            and not any((row.get('selected') or {}).get('sha256') in bans for row in previous['shots'])
            and not assets_v2.bytes_problem(previous)):
        dec = assets_v2.decide({**plan_, 'shots': repair}, beats, ctx.dir, find, _rank(cv.FF), ff=cv.FF)
        new = {s['shot_id']: s for s in dec['shots']}
        dec['shots'] = [new.get(s['shot_id'], s) for s in previous['shots']]
        dec['inputs'] = previous['inputs']
        dec['provider_errors'] = previous.get('provider_errors', {})
    else:
        _archives_reachable(ctx, recipe_sources, pro)
        dec = assets_v2.decide(plan_, beats, ctx.dir, find, _rank(cv.FF), ff=cv.FF, bans=bans)
        dec = assets_v2.label_selected(dec, beats, str(read_json(ctx.dir / 'creative_profile.json').get('locale') or 'en'), None)
        dec['provider_errors'] = dict(recipe_sources.PROVIDER_ERRORS)
    write_json(ctx.dir / assets_v2.FILE, dec)
    if dec['unfilled_beats']:
        down = '; '.join(f'{k}: {v}' for k, v in dec['provider_errors'].items())
        raise Hold('no accepted licensed picture or planned graphic for beat(s) ' + ', '.join(dec['unfilled_beats'])
                   + ' - replan those beats (asset_decisions.json lists every refused candidate and why)'
                   + (f'. Archives that could not be searched: {down}' if down else ''))
    sel = sum(1 for r in dec['shots'] if r['selected'])
    gfx = sum(1 for r in dec['shots'] if (r['fallback'] or {}).get('kind') == 'graphic')
    return f"{sel} shots with licensed assets, {gfx} original graphics, {len(dec['shots']) - sel - gfx} merged into sibling shots"


def render(ctx):
    """Phase 8.3/8.4: frame-accurate timeline, motivated framing, explanatory graphics, speech-group captions."""
    snapshot(ctx)
    require_lock(ctx, repairing_stage="render")
    for need in ('directed_plan.json', 'asset_decisions.json', 'narration.wav', 'alignment.json'):
        if not (ctx.dir / need).exists():
            raise Hold(f'render needs {need} (run the earlier documentary_v2 stages first)')
    from sections.edit.run import render_pro
    return render_pro(ctx, 'studio.pro.render_v2')


def voice(ctx):
    """Phase 8.5: lexicon-normalised segments, cached takes, voice-only alignment, targeted repair (<= 2 rounds)."""
    snapshot(ctx)
    require_lock(ctx)
    from sections.voice.run import narration_v2
    rep = narration_v2(ctx, 'voice')
    return (f"narration {rep.get('accuracy', 0):.1%} ASR word accuracy (diagnostic); repair rounds "
            f"{len(rep.get('repair_rounds') or [])}; to listen: {', '.join(rep.get('listen') or []) or 'none'}")


def align(ctx):
    """Phase 8.5: the alignment must belong to the current narration; unresolved critical/high flags hold."""
    snapshot(ctx)
    from sections.voice.run import narration_v2
    rep = narration_v2(ctx, 'align')
    report = read_json(ctx.dir / 'voice_report.json') or {}
    from sections.voice import align as aligner
    alignment = read_json(ctx.dir / 'alignment.json') or {}
    manifest = read_json(ctx.dir / 'narration_manifest.json') or {}
    audio = {r['id']: r['audio_sha256'] for r in manifest.get('segments') or []}
    state = aligner.unresolved(alignment, read_json(ctx.dir / 'voice_listening.json') or {}, audio)
    blocking = state['blocking'] + [f for r in manifest.get('segments') or [] for f in r.get('flags') or []]
    if blocking:
        first = blocking[0]
        raise Hold(f"voice: {len(blocking)} unresolved flag(s) after {len(report.get('repair_rounds') or [])} repair "
                   f"round(s), e.g. {first.get('kind')} '{first.get('expected') or first.get('term') or ''}' in "
                   f"{first.get('segment')} - listen: python -m studio listen {ctx.dir}")
    waiting = sorted({str(f.get('term') or f.get('expected')) for f in state['listen']})
    return (f"alignment of the current narration: {rep.get('accuracy', alignment.get('accuracy', 0)):.1%} (diagnostic); "
            f"pronunciation to confirm by listening: {', '.join(waiting) or 'none'}")


def _editorial_de(ctx, snap):
    from sections.tiktok import adapt_v2
    from sections.writing import editorial_v2
    en = _english(ctx)
    src = adapt_v2.english_source(read_json(en / 'pro_job.json'), read_json(en / 'beats.json')['beats'],
                                  read_json(en / 'editorial.json'))
    pro = read_json(ctx.dir / 'pro_job.json')
    if pro.get('source_script_hash') != src['script_hash']:
        raise Hold('the English script changed after this German adaptation - adapt again')
    try:
        final, record, beats, loc = adapt_v2.editorial(pro, src, snap, job_id=ctx.dir.name)
    except ValueError as exc:
        if str(exc).startswith('HOLD:'):
            raise Hold('German editorial: ' + str(exc)[5:].strip()) from exc
        raise
    if loc:
        loc['english_video'] = str(en)
        write_json(ctx.dir / adapt_v2.FILE, loc)
        if loc['new_facts']:
            raise Hold('German re-adaptation adds facts that must be verified first')
    if 'schema_version' not in beats:
        beats = {'schema_version': 1, 'job_id': ctx.dir.name, 'locale': 'de',
                 'inputs': {'script_hash': editorial_v2.script_digest(final['script'])}, 'beats': final['beats']}
    write_json(ctx.dir / 'pro_job.json', final)
    write_json(ctx.dir / editorial_v2.EDITORIAL, record)
    write_json(ctx.dir / editorial_v2.BEATS, beats)
    return f"German editorial PASS {record['score']['total']}/100 after {len(record['rounds']) - 1} re-adaptation(s)"


def reuse_candidates(ctx, shot, folder):
    """German copy: the English pictures chosen for this shot's English source beats, copied (with their licence
    sidecar) into the copy's own folder so the critic can judge them again against the German narration."""
    import shutil
    from pathlib import Path
    loc = read_json(ctx.dir / 'localization.json') or {}
    en = Path(loc.get('english_video') or '')
    if not en.name:
        return []
    beat_map = {m['de']: m['en'] for m in loc.get('map') or []}
    en_dec = read_json(en / 'asset_decisions.json') or {}
    out = []
    for r in en_dec.get('shots') or []:
        sel = r.get('selected')
        if not sel or r.get('beat_id') not in beat_map.get(shot['beat_id'], []):
            continue
        src = Path(sel['path'])
        if not src.is_absolute():
            src = (Path.cwd() / src).resolve()
        if not src.exists():
            continue
        dst = folder / 'reuse' / src.name
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
        if src.with_suffix('.json').exists():
            shutil.copy2(src.with_suffix('.json'), dst.with_suffix('.json'))
        out.append(str(dst))
    return out


MAX_CREATIVE_REPAIRS = 2


def _creative_repair(ctx, plan_):
    """Deterministic automatic repairs only: a wrong picture is banned (by its bytes) for this video and the shots are
    decided again; a voice defect re-takes the segment(s) at its time. Then render. -> what was done."""
    import time
    from sections.voice.run import narration_v2
    t0 = time.time()
    done = []
    bans = read_json(ctx.dir / 'asset_bans.json') or {}
    dec = {r['shot_id']: r for r in (read_json(ctx.dir / 'asset_decisions.json') or {}).get('shots') or []}
    redo_visuals = False
    for d in [x for x in plan_ if x['root_cause'] == 'asset']:
        sel = (dec.get(d.get('shot_id')) or {}).get('selected') or {}
        if sel.get('sha256'):
            bans[sel['sha256']] = {'reason': f"{d.get('id')}: {d.get('what')}"[:200], 'shot_id': d.get('shot_id'), 'file': sel.get('file')}
            redo_visuals = True
            done.append(f"banned {sel.get('file')} for {d.get('shot_id')}")
    if redo_visuals:
        write_json(ctx.dir / 'asset_bans.json', bans)
        visuals(ctx)
    man = read_json(ctx.dir / 'narration_manifest.json') or {}
    segs = sorted({r['id'] for d in plan_ if d['root_cause'] == 'voice' for r in man.get('segments') or []
                   if r['start'] - 0.2 <= float(d.get('start') or 0) <= r['end'] + 0.2})
    if segs:
        from studio import legacy
        import subprocess
        py = ctx.cfg.get('python') or str(legacy.venv_python())
        subprocess.run([py, '-W', 'ignore', '-m', 'studio.pro.narration_v2', 'speak', str(ctx.dir), '--only', ','.join(segs)],
                       check=True, capture_output=True, cwd=str(legacy.AGENCY))
        narration_v2(ctx, 'align')
        done.append(f"re-took voice segment(s) {', '.join(segs)}")
    if done:
        render(ctx)
    return {'actions': done, 'seconds': round(time.time() - t0, 1)}


def review(ctx):
    """Phase 8.7: independent creative review of the actual render; bounded automatic repair; honest HOLD.
    performance.json (8.8) is written whatever the outcome."""
    from studio import performance
    from sections.writing import editorial_v2
    try:
        out = _review(ctx)
        if (ctx.dir / editorial_v2.DIAGNOSTIC).exists():
            out = f'DIAGNOSTIC ONLY (editorial HELD, not a qualified production video): {out}'
        return out
    finally:
        performance.build(ctx.dir, getattr(getattr(ctx, 'cfg', None), 'studio_dir', None))


def _review(ctx):
    snap = snapshot(ctx)
    from sections.platform.paths import add_import_paths
    add_import_paths()
    import comic_video as cv
    from studio.pro import creative_review_v2 as crv
    if not (ctx.dir / 'video.mp4').exists():
        raise Hold('creative review needs the rendered video.mp4')
    repairs = read_json(ctx.dir / 'creative_repairs.json') or {'rounds': []}
    while True:
        rec = crv.review(ctx.dir, snap, ff=cv.FF)
        sc = rec['score']
        if sc['decision'] == 'PASS':
            return f"creative PASS {sc['total']}/100 (no dimension below {snap['payload']['creative_rubric']['min_rating']})"
        if sc['decision'] == 'HOLD':
            raise Hold('creative review: ' + '; '.join(sc['hard_failures'])[:500])
        if sc['decision'] == 'UNVERIFIABLE':
            why = sc['missing_evidence'] + [f"{k} unverified" for k in sc['unverified']]
            raise Hold(f"creative review cannot decide ({sc['total']}/100 on the verified dimensions): "
                       + '; '.join(why)[:300] + (f" - {sc['listening']}" if rec['gates']['listened'][0] is None else ''))
        auto = rec['repair_plan']['automatic']
        if (auto and not (read_json(ctx.dir / 'pro_job.json') or {}).get('creative_single_pass')
                and len(repairs['rounds']) < MAX_CREATIVE_REPAIRS):
            done = _creative_repair(ctx, auto)
            repairs['rounds'].append({'before': sc, 'defects': [d.get('id') for d in auto], **done})
            write_json(ctx.dir / 'creative_repairs.json', repairs)
            if done['actions']:
                continue
        owner = rec['repair_plan']['owner']
        routes = ', '.join(f"{stage} ({', '.join(map(str, ids))})" for stage, ids in owner.items()) or 'see creative_qc.json'
        raise Hold(f"creative review {sc['total']}/100 after {len(repairs['rounds'])} automatic repair round(s); "
                   f"below minimum: {', '.join(sc['below_minimum']) or 'none'}; run again from: {routes}")
