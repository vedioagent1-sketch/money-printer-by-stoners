import {get, post} from '../core/api.js';
import {h, mount, announce} from '../core/dom.js';
import {askConfirm} from '../core/ask.js';
import {creativePicker} from '../components/creative.js';

// Get started: seven steps for a new installation (onboarding/quickstart.py + onboarding/setup_flow.py).
// Scan -> Connect your tools -> Your channel -> Choose the style -> How much and when -> First video -> Go live.
// Each step unlocks when the one before it is done. Nothing is posted before Go live.

const api = (path, body) => (body === undefined ? get('/api/onboarding' + path) : post('/api/onboarding' + path, body));
async function waitJob(id, alive) {
  for (;;) {
    await new Promise(r => setTimeout(r, 1500));
    if (!alive()) return null;
    const j = await api('/job/' + id);
    if (j.status === 'done') return j.result;
    if (j.status === 'failed') throw new Error(j.error || 'failed');
  }
}
const ext = (href, text) => h('a', {href, target: '_blank', rel: 'noopener'}, text, ' ↗');
const row = (ok, text, sub) => h('div', {class: 'check-row'}, h('span', {'aria-hidden': 'true'}, ok ? '✅' : '⬜'),
  h('div', null, h('span', {class: 'sr-only'}, ok ? 'Done: ' : 'To do: '), text, sub ? h('div', {class: 'muted small'}, sub) : null));

export function startPage(outlet) {
  const steps = h('ol', {class: 'stepper-list', 'aria-label': 'Steps'});
  const card = h('section', {class: 'panel', 'aria-live': 'polite'});
  mount(outlet, h('h1', null, 'My channel'),
    h('p', {class: 'muted'}, 'Set up once, then the factory makes, checks and posts your videos - you stay in control.'), steps, card,
    h('p', {class: 'muted small'}, 'Every option can be changed later in ', h('a', {href: '#/setup'}, 'Setup'), ' and ',
      h('a', {href: '#/platforms'}, 'Platform settings'), '.'));
  let s = null, view = 0, busy = false, alive = true, timer = null;
  const isAlive = () => alive;
  const msg = h('p', {role: 'status', class: 'small'});

  async function act(button, fn, working) {
    if (busy) return;
    busy = true;
    const label = button.textContent;
    button.disabled = true;
    button.textContent = working || 'Working…';
    try {
      const r = await fn();
      s = (r && r.flow) ? r : await api('/quick');
      if (r && r.message) msg.textContent = r.message;
      view = 0; draw();
      if (r && r.message) { msg.textContent = r.message; announce(r.message); }
    } catch (err) { msg.textContent = err.message; announce(err.message); button.disabled = false; button.textContent = label; }
    finally { busy = false; }
  }
  const button = (text, fn, working, primary = false) => h('button', {type: 'button', class: primary ? 'primary' : '', onclick: e => act(e.currentTarget, fn, working)}, text);
  const next = () => h('button', {type: 'button', class: 'primary', onclick: () => { view = 0; draw(); }}, 'Next →');

  function drawSteps(n) {
    const f = s.flow;
    mount(steps, f.steps.map((st, i) => {
      const k = i + 1;
      const open = k <= f.next;
      const inner = [h('span', {class: 'dot', 'aria-hidden': 'true'}, st.done && k !== n ? '✓' : String(k)),
        h('span', {class: 'label'}, st.name, h('span', {class: 'sr-only'}, st.done ? ' (done)' : ''))];
      return h('li', {class: k === n ? 'on' : st.done ? 'done' : ''},
        open ? h('button', {type: 'button', 'aria-current': k === n ? 'step' : null, onclick: () => { view = k; draw(); }}, ...inner)
             : h('span', null, ...inner));
    }));
    steps.style.setProperty('--n', String(f.steps.length));
  }

  function draw() {
    if (!alive || !s) return;
    clearTimeout(timer);
    if (!s.flow) { mount(card, h('p', {role: 'alert'}, 'Setup check failed: ', s.flow_error || 'unknown')); return; }
    const f = s.flow;
    if (s.live.on && !view) {                      // live: My channel is the channel's home - no setup steps
      mount(steps);
      mount(card, h('h2', null, s.connect.channel.name || 'Your channel'), home,
        h('div', {class: 'actions'}, button('Pause posting', () => api('/quick/live', {on: false}).then(r => { location.reload(); return r; }), 'Pausing…'),
          h('a', {href: '#/setup'}, 'Change setup')), msg);
      drawHome();
      return;
    }
    const n = view || f.next;
    drawSteps(n);
    const title = t => h('h2', null, `Step ${n} · ${t}`);
    if (n === 1) {
      const c = s.connect.computer;
      mount(card, title('Scan this computer'),
        h('p', null, 'The factory checks this computer: memory, disk, video tools, voices and the AI models it needs.'),
        row(c.checked && c.ok, !c.checked ? 'Not scanned yet' : c.ok ? 'This computer is ready to make videos' : 'Something is missing',
          c.checked && !c.ok ? c.problems.join(' · ') : ''),
        h('div', {class: 'actions'}, button(c.checked ? 'Scan again' : 'Start the scan',
          async () => { await waitJob((await api('/scan', {})).job, isAlive); }, 'Scanning… (about a minute)', !c.checked),
          c.checked ? next() : null), msg);
    } else if (n === 2) {
      const t = f.tools, b = f.browser, ch = s.connect.channel;
      const id = h('input', {type: 'text', placeholder: 'Paste your YouTube channel link or ID (starts with UC)', 'aria-label': 'YouTube channel ID'});
      const tool = (ok, name, st, key) => h('div', null, row(ok, name, st.why),
        ok ? null : h('div', {class: 'actions'}, st.installed === false ? ext(st.link, `Install ${name}`)
          : button(`Sign in to ${name}`, () => api('/quick/sign-in', {tool: key}), 'Opening the sign-in page…', true)));
      mount(card, title('Connect your tools'),
        h('p', null, 'The factory works with your own accounts: Claude and/or Codex research, write and check (one is enough, both is best), ChatGPT draws every picture, ' +
          'BrowserOS posts to your YouTube. Sign-in pages open in your browser; the factory never sees a password.'),
        tool(t.claude.ok, 'Claude', t.claude, 'claude'),
        tool(t.codex.ok, 'Codex (your ChatGPT plan)', t.codex, 'codex'),
        t.done && !t.both ? h('p', {class: 'muted small'}, 'One is enough to run everything. Connecting both is recommended: they share the work and cover each other\'s usage limits.') : null,
        row(ch.ok, ch.ok ? `YouTube channel: ${ch.name || ch.id}` : 'Your YouTube channel', ch.ok ? ch.id : 'Paste its link or ID'),
        ch.ok ? null : h('div', {class: 'actions'}, id, button('Connect channel', () => api('/quick/channel-id', {id: id.value}), 'Connecting…', true),
          ext('https://www.youtube.com/account_advanced', 'Find my channel ID')),
        row(b.ok, 'BrowserOS signed in to YouTube and ChatGPT', b.ok ? `checked ${String(b.at || '').replace('T', ' ')}` : b.why),
        h('div', {class: 'actions'},
          button(b.at ? 'Check again' : 'Check BrowserOS', async () => { await waitJob((await api('/quick/browser-check', {})).job, isAlive); }, 'Checking BrowserOS… (about 20 seconds)', !b.ok),
          b.ok || !b.browser ? null : button('Open YouTube in BrowserOS', () => api('/quick/sign-in', {tool: 'youtube'}), 'Opening…'),
          b.ok || !b.browser ? null : button('Open ChatGPT in BrowserOS', () => api('/quick/sign-in', {tool: 'chatgpt'}), 'Opening…'),
          h('button', {type: 'button', onclick: () => refresh()}, 'Refresh'),
          f.steps[1].done ? next() : null), msg);
    } else if (n === 3) {
      const ch = s.channel;
      if (ch.chosen) {
        mount(card, title('Your channel'), h('p', null, h('b', null, ch.name || 'Your channel'), ' – ', ch.about),
          h('div', {class: 'actions'}, next(),
            h('button', {type: 'button', onclick: () => { s.channel = {chosen: false}; view = 3; draw(); }}, 'Set up a different channel')), msg);
      } else {
        const about = h('input', {type: 'text', maxlength: 200, placeholder: 'e.g. The original comic stories of famous heroes', 'aria-label': 'What your channel is about'});
        mount(card, title('Your channel'), h('p', null, 'What is your channel about? One sentence is enough – for an existing channel, describe what it already posts.'), about,
          h('div', {class: 'actions'}, button('Set up my channel →', async () => { await waitJob((await api('/quick/about', {about: about.value})).job, isAlive); }, 'Thinking… (about 30 seconds)', true)), msg);
      }
    } else if (n === 4) {
      const st = f.style;
      const lpw = h('select', {'aria-label': 'Long videos per week'}, [1, 2, 3, 4, 5, 6, 7].map(x => h('option', {value: x, ...(x === 2 ? {selected: ''} : {})}, `${x} a week`)));
      const cards = Object.entries(st.options).map(([key, o]) => h('div', {class: `card style-card${st.chosen === key ? ' selected' : ''}`},
        h('h3', {class: 'card-title'}, o.name, st.chosen === key ? ' ✓' : ''), h('p', {class: 'small'}, o.line),
        o.samples.length ? h('p', {class: 'small'}, 'Examples: ', o.samples.map((u, i) => [i ? ' · ' : '', ext(u, `video ${i + 1}`)])) : null,
        key === 'comic_story' ? h('p', {class: 'small'}, 'Long videos: ', lpw, ' (each one becomes about 10 Shorts)') : null,
        h('div', {class: 'actions'}, button(st.chosen === key ? 'Chosen' : 'Choose this style',
          () => api('/quick/style', {style: key, long_per_week: +lpw.value}), 'Saving…', st.chosen !== key))));
      const extra = h('div');
      mount(card, title('Choose the style'), h('p', null, 'How your videos look and are made.'),
        h('div', {class: 'cards'}, cards), extra, st.chosen ? h('div', {class: 'actions'}, next()) : null, msg);
      if (st.chosen === 'factory') {
        creativePicker(extra, {onSaved: async () => { s = await api('/quick'); draw(); }}).catch(err => mount(extra, h('p', {class: 'warn'}, err.message)));
      }
    } else if (n === 5) {
      const a = f.amounts;
      const num = (label, value, max) => { const el = h('input', {type: 'number', min: '0', max: String(max), value: String(value)}); return [el, h('label', {class: 'field'}, h('span', null, label), el)]; };
      const [lp, lpL] = num('Long videos per week', a.long_per_week, 7);
      const [sp, spL] = num('Shorts posted per day', a.shorts_per_day, 5);
      const times = h('input', {type: 'text', value: a.short_times.join(', '), 'aria-label': 'Short posting times'});
      const [im, imL] = num('Pictures per comic video (ChatGPT)', a.comic_images || 150, 200);
      const [clips, clipsL] = num('Codex action clips per comic video (0 = off)', a.comic_clips || 0, 20);
      const appr = h('select', {'aria-label': 'Before posting'}, h('option', {value: 'each'}, 'Wait for my approval (Release center)'),
        h('option', {value: 'auto', ...(a.approve === 'auto' ? {selected: ''} : {})}, 'Post automatically after every check'));
      mount(card, title('How much and when'),
        h('div', {class: 'form-row'}, lpL, spL, h('label', {class: 'field'}, h('span', null, 'Short posting times'), times)),
        f.comic ? h('div', {class: 'form-row'}, imL, clipsL) : null,
        h('label', {class: 'field'}, h('span', null, 'Before posting'), appr),
        h('p', {class: 'muted small'}, 'Pictures come from your ChatGPT chat; the factory never draws more than this per video. Codex animation is optional. At 0 or when no clip is available, the factory uses local motion.'),
        h('div', {class: 'actions'}, button('Save', async () => {
          const auto = appr.value === 'auto';
          if (auto && !(await askConfirm('Post automatically? Finished videos that pass every check are posted without asking you. The red "Stop all publishing" button still stops everything.', 'Post automatically', true))) return null;
          return api('/quick/amounts', {long_per_week: +lp.value, shorts_per_day: +sp.value, short_times: times.value.split(/[ ,]+/).filter(Boolean),
            comic_images: +im.value, comic_clips: +clips.value, approve: appr.value, confirm_auto: auto});
        }, 'Saving…', true), f.steps[4].done ? next() : null), msg);
    } else if (n === 6) {
      if (!f.comic) {                            // the factory's own test video (unchanged)
        const t = s.test;
        const making = ['making', 'fixing'].includes(t.state);
        mount(card, title('First video'),
          t.state === 'good' ? [row(true, 'Good to go', "This video passed all of the factory's checks. Nothing was posted."),
            h('video', {controls: true, preload: 'metadata', playsinline: true, src: t.video, class: 'preview'}),
            h('div', {class: 'actions'}, t.watched ? next() : button("I watched it, it's good →", () => api('/quick/watched', {id: t.id}), 'Saving…', true))]
          : [h('p', null, t.message || 'The factory makes one test video and checks it. Nothing is posted.'),
            making ? null : h('div', {class: 'actions'}, button('Make my test video', () => api('/quick/test', {}), 'Starting…', true))], msg);
        if (making) timer = setTimeout(refresh, 8000);
        return;
      }
      const fv = f.first;
      const floorLink = fv.id ? h('a', {href: '/static/factory-floor.html?job=' + encodeURIComponent(fv.id),
                                       target: '_blank', rel: 'noopener'}, 'Open Factory Floor ↗') : null;
      if (fv.state === 'none') {
        const topic = h('input', {type: 'text', maxlength: 200, placeholder: 'e.g. The ENTIRE Story of Doctor Doom', 'aria-label': 'Topic of your first video'});
        mount(card, title('First video'), h('p', null, 'Your first comic video: a long video plus a Short per chapter. You watch it here before anything is posted.'),
          topic, h('div', {class: 'actions'}, button('Make my first video', async () => {
            const r = await api('/quick/first-video', {topic: topic.value});
            try { await post('/api/v2/engine/control', {action: 'start'}); } catch { /* already running */ }
            return {...r, message: 'Ordered - the engine is making it now. Progress shows below.'};
          }, 'Ordering…', true)),
          h('p', {class: 'muted small'}, 'The engine must be running to make it: it starts when you press "Start making it now" below or at Go live.'),
          msg);
      } else if (fv.state === 'ready' || fv.state === 'good') {
        mount(card, title('First video'), h('p', null, h('b', null, fv.title)),
          h('video', {controls: true, preload: 'metadata', playsinline: true, src: fv.video, class: 'preview'}),
          h('div', {class: 'actions'}, fv.state === 'good' ? next() : button("I watched it, it's good →", () => api('/quick/first-good', {video_sha256: fv.video_sha256}), 'Saving…', true),
            h('a', {href: '#/releases'}, 'Open Release center'), floorLink), msg);
      } else {
        const badge = fv.stopping ? ['stopped', 'Stopping…'] : fv.running ? ['working', 'Working'] :
          fv.state === 'failed' ? (fv.held && fv.held.reasons && fv.held.reasons.length ? ['needs', 'Needs you'] : ['stopped', 'Stopped'])
          : ['', 'Waiting to start'];
        const pct = Math.round(100 * (fv.done || 0) / (fv.total || 1));
        const tick = st => ({done: '✓', failed: '!', skipped: '–'}[st] || '');
        mount(card, h('div', {class: 'vstatus'},
          h('div', {class: 'vstatus-head'},
            h('div', null, h('div', {class: 'eyebrow'}, `Step 6 · First video`), h('h2', null, fv.title || 'Your first video')),
            h('span', {class: `badge ${badge[0]}`, role: 'status'}, badge[1])),
          h('div', null,
            h('div', {class: 'vstatus-now'},
              h('span', null, fv.running ? 'Now: ' : fv.state === 'failed' ? 'Stopped at: ' : 'Next: ',
                h('b', null, fv.stage_name || fv.stage || 'starting'), fv.note ? h('span', {class: 'muted'}, ` – ${fv.note}`) : null),
              h('span', {class: 'muted'}, `${fv.done || 0}/${fv.total || 0} · ${pct}%`)),
            h('progress', {max: String(fv.total || 1), value: String(fv.done || 0), style: 'margin-top:10px'})),
          (fv.timeline || []).length ? h('ol', {class: 'timeline', 'aria-label': 'Production steps'},
            fv.timeline.map(t => h('li', {class: t.status === 'running' && fv.stopping ? 'failed' : t.status},
              h('span', {class: 'tick', 'aria-hidden': 'true'}, tick(t.status)),
              h('span', null, t.name, h('span', {class: 'sr-only'}, ` (${t.status})`))))) : null,
          floorLink,
          fv.opening_pilot?.status === 'pass' && fv.opening_pilot.url
            ? h('div', {class: 'callout'}, h('b', null, 'Opening screen passed. '),
                h('a', {href: fv.opening_pilot.url, target: '_blank', rel: 'noopener'}, 'Watch the factory’s opening test'),
                ' The full video will still need its own review.') : null,
          fv.held ? heldBox(fv) : fv.wait ? h('div', {class: 'callout'}, fv.wait) : null,
          h('div', {class: 'meta'},
            h('span', null, 'Pictures per video: ', h('b', null, String(fv.budget))),
            h('span', null, 'A whole video takes a few hours – you can close this page, it keeps working.')),
          h('div', {class: 'actions'},
            fv.stopping ? null
            : fv.running ? button('Stop now', async () => {
                if (!(await askConfirm('Stop the step that is working on this video now? It is not retried by itself - ' +
                  'afterwards you choose what runs next.', 'Stop now', true))) return null;
                return {...(await api('/quick/first-stop', {})), message: 'Stopping - the step ends in a few seconds.'};
              }, 'Stopping…')
            : button('Make it again from the script', async () => {
                const n = await remakeBox(fv.budget);
                if (n === null) return null;
                const r = await api('/quick/first-remake', {pictures: n});
                try { await post('/api/v2/engine/control', {action: 'start'}); } catch { /* already running */ }
                return {...r, message: `Remaking it from the script with ${n} pictures.`};
              }, 'Starting…', !fv.held),
            fv.running || fv.held || fv.stopping ? null : button('Start making it now', async () => {
              try { await post('/api/v2/engine/control', {action: 'start'}); } catch (err) { if (!/already running/.test(err.message)) throw err; }
              return {...(await api('/quick')), message: 'The engine is running - it works on this video now.'};
            }, 'Starting the engine…'),
            h('span', {class: 'spacer'}),
            h('a', {href: '#/live'}, 'Live work →'), h('a', {href: '#/repairs'}, 'Repair center →')),
          msg));
        timer = setTimeout(refresh, 8000);
      }
    } else {
      mount(card, title('Go live'),
        row(true, `YouTube: ${s.connect.channel.name || s.connect.channel.id}`),
        row(true, 'Every video is labelled as made with AI and credits the character owners.'),
        row(true, 'Every video is checked before posting; a video that fails is held and never posted.'),
        row(true, f.amounts.approve === 'auto' ? 'Videos post automatically after every check.' : 'Each video waits for your approval in the Release center.'),
        s.live.on ? [row(true, "You're live", `since ${String(s.live.at || '').replace('T', ' ')}`), home,
                     h('div', {class: 'actions'}, button('Pause posting', () => api('/quick/live', {on: false}), 'Pausing…'))]
                  : h('div', {class: 'actions'}, button('Go live', () => api('/quick/live', {on: true}).then(r => { location.reload(); return r; }), 'Going live…', true)), msg);
      if (s.live.on) drawHome();
    }
  }
  // the remake question, on the page (native pop-ups can be answered by the browser itself): how many pictures
  function remakeBox(budget) {
    return new Promise(resolve => {
      const n = h('input', {type: 'number', min: '8', max: '200', value: String(budget || 150), 'aria-label': 'Pictures for this video'});
      const go = h('button', {type: 'button', class: 'primary'}, 'Start the remake');
      const no = h('button', {type: 'button'}, 'Cancel');
      const err = h('p', {role: 'alert', class: 'small'});
      const box = h('dialog', {class: 'ask'}, h('div', {class: 'ask-body'},
        h('h3', null, 'Make it again from the script'),
        h('p', null, 'A NEW script and NEW pictures for this subject, then voice, render and the quality check. ' +
          'The old pictures are kept aside, never mixed in.'),
        h('label', {class: 'field'}, h('span', null, 'Pictures for this video (ChatGPT)'), n),
        h('p', {class: 'muted small'}, 'About 150 gives a new picture every ~3 seconds, like the reference channels; ' +
          'drawing that many takes several hours. This also becomes your picture budget for the next videos.'), err),
        h('div', {class: 'actions'}, go, no));
      const done = v => { box.close(); box.remove(); resolve(v); };
      go.addEventListener('click', () => {
        const v = Math.round(+n.value);
        if (!(v >= 8 && v <= 200)) { err.textContent = 'Type a number from 8 to 200.'; return; }
        done(v);
      });
      no.addEventListener('click', () => done(null));
      box.addEventListener('cancel', e => { e.preventDefault(); done(null); });
      document.body.append(box);
      box.showModal();
      n.focus(); n.select();
    });
  }
  // a stopped step: why (the reviewer's own points) and one button that fixes it the engine's way
  function heldBox(fv) {
    const review = fv.stage === 'review';
    const byOwner = /stopped by the owner/.test(fv.wait || '');
    return h('div', {class: `callout ${review ? 'warn' : byOwner ? '' : 'bad'}`},
      h('p', null, h('b', null, review
        ? `Quality check: ${fv.held.score ?? '?'} / 100 – it needs 80, so nothing was posted.`
        : byOwner ? 'You stopped this step.' : 'This step stopped.')),
      review ? h('ul', {class: 'small'}, fv.held.reasons.map(r => h('li', null, r)))
             : byOwner ? h('p', {class: 'muted small'}, 'Continue it, or make the whole video again from the script.')
             : h('p', {class: 'muted small'}, fv.wait),
      h('p', {class: 'muted small'}, review && fv.held.redraw.length
        ? `${fv.held.redraw.length} pictures are redrawn to fix this (${fv.held.redraw.join(', ')}), then the video is ` +
          'voiced, rendered and checked again – about 1–2 hours. The other pictures stay as they are.'
        : review
        ? 'Fixes made since are used when the video is rendered again (about 40 minutes), then it is checked again.'
        : byOwner ? '' : 'Trying again often works when the cause was temporary (a busy browser, a full disk, a time-out).'),
      h('div', {class: 'actions'}, button(review && fv.held.redraw.length ? `Redraw ${fv.held.redraw.length} pictures and make it again`
                                               : review ? 'Fix and make it again' : byOwner ? 'Continue this step' : 'Try this step again', async () => {
        const r = await api('/quick/first-redo', {});
        try { await post('/api/v2/engine/control', {action: 'start'}); } catch { /* already running */ }
        return {...r, message: review ? 'Rendering again – the check runs after it.' : 'Trying again now.'};
      }, 'Starting…', true)));
  }
  // after Go live: the channel's home - what is being made, what waits for you, what was posted, what is held
  const home = h('div', {class: 'home'});
  async function drawHome() {
    let d;
    try { d = await api('/home'); } catch (err) { mount(home, h('p', {class: 'warn'}, err.message)); return; }
    const eng = d.engine.paused ? 'Paused' : d.engine.state === 'running' ? 'Running' : 'Stopped';
    const engBtn = d.engine.state !== 'running'
      ? button('Start the engine', () => post('/api/v2/engine/control', {action: 'start'}).then(() => api('/quick')), 'Starting…', true)
      : d.engine.paused ? button('Resume', () => post('/api/v2/engine/control', {action: 'resume'}).then(() => api('/quick')), 'Resuming…', true)
        : button('Pause', () => post('/api/v2/engine/control', {action: 'pause', reason: 'owner'}).then(() => api('/quick')), 'Pausing…');
    const vrow = v => h('li', null, h('a', {href: `#/video/${encodeURIComponent(v.id)}`}, v.title), ' – ',
      h('b', null, v.stage), ` (${v.done}/${v.total})`, v.why ? h('div', {class: 'muted small'}, v.why) : null);
    mount(home,
      h('section', {class: 'panel'}, h('h3', {class: 'card-title'}, `Engine: ${eng}`), h('div', {class: 'actions'}, engBtn,
        h('a', {href: '#/live'}, 'Live work'), h('a', {href: '#/pipeline'}, 'Production pipeline'))),
      h('section', {class: 'panel'}, h('h3', {class: 'card-title'}, 'Making now'),
        d.making.length ? h('ul', null, d.making.map(vrow)) : h('p', {class: 'muted'},
          `Nothing right now. Next video starts ${d.next_video || 'on the next planned day'}.`)),
      d.held.length ? h('section', {class: 'panel'}, h('h3', {class: 'card-title'}, '⚠ Needs a fix'), h('ul', null, d.held.map(vrow)),
        h('div', {class: 'actions'}, h('a', {href: '#/repairs'}, 'Open Repair center'))) : null,
      h('section', {class: 'panel'}, h('h3', {class: 'card-title'}, `Waiting for your approval: ${d.waiting_approval}`),
        d.waiting_approval ? h('div', {class: 'actions'}, h('a', {href: '#/releases'}, 'Watch and approve')) : null),
      h('section', {class: 'panel'}, h('h3', {class: 'card-title'}, 'Posted'),
        d.posted.length ? h('ul', null, d.posted.map(p => h('li', null, p.url ? ext(p.url, p.title) : p.title,
          h('span', {class: 'muted small'}, p.scheduled ? ` – scheduled ${p.scheduled}` : ` – ${p.at}`)))) : h('p', {class: 'muted'}, 'Nothing yet.')));
  }

  async function refresh() {
    try { s = await api('/quick'); if (s.flow && view > s.flow.next) view = 0; draw(); }
    catch (err) { mount(card, h('p', {role: 'alert'}, err.message)); }
  }
  refresh();
  const homeTimer = setInterval(() => { if (s && s.live && s.live.on && (view || s.flow.next) === 7) drawHome(); }, 30000);
  return () => { alive = false; clearTimeout(timer); clearInterval(homeTimer); };
}
