#!/usr/bin/env python3
"""Cosette: sort a messy folder one thing at a time, in your browser. Everything stays on this computer.

  cosette [folder]          start, and open the browser
  cosette --undo folder     put everything back where it was
"""
import argparse, collections, functools, hashlib, hmac, json, mimetypes, os, re, secrets, subprocess, sys, tempfile, threading, time, webbrowser, zipfile
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

HERE = os.path.dirname(os.path.abspath(__file__))
if not __package__: sys.path.insert(0, os.path.dirname(HERE))  # also works as: python path/to/cosette
from cosette import VERSION  # noqa: E402
HOME = os.path.realpath(os.path.expanduser('~'))
CACHE = os.path.join(HOME, '.cosette')  # recent folders and small pictures, never your files
STORE = '.cosette'                      # inside the folder being sorted: choices and the undo list, so they travel with it
ROOT = None                            # the folder being sorted
PORT, KEY = 8777, secrets.token_urlsafe(18)
MAC, WIN = sys.platform == 'darwin', os.name == 'nt'
SORTED, BIN = 'Sorted', 'To delete'
SECRET = re.compile(r'passw|credential|secret|token|\.env|\.pem$|\.key$|\.p12$|id_rsa|login', re.I)
# Types Quick Look (Mac) draws quickly. Zip and EPS hang it, so they are left out.
THUMB = set('png jpg jpeg webp heic heif avif gif svg tif tiff bmp dng psd ai pdf mp4 mov m4v mp3 m4a wav docx doc xlsx xls xlsm pptx html rtf ttf otf stl eml'.split())
WEB = set('png jpg jpeg webp avif gif svg bmp'.split())  # any browser shows these
TEXT = set('txt md csv json py js jsx ts tsx css scss sql php xml yml yaml log srt sh ini toml'.split())  # shown as text in the page
RAW = WEB | set('mp4 mov m4v webm mp3 m4a wav ogg pdf'.split())
OPEN = (THUMB - {'html', 'svg'}) | {'txt', 'md', 'csv', 'log'}
PROGRAM = {'.git', 'node_modules', 'package.json', 'composer.json', 'wp-admin', 'pyvenv.cfg', 'site-packages'}
SKIP = {'node_modules', '.git', 'site-packages', '__pycache__'}
JUNK = {'desktop.ini', 'thumbs.db'}
LIMIT = 50000  # shortcut: a bigger folder is counted up to here, raise it if exact totals matter
lock, drawing = threading.Lock(), threading.Semaphore(6)

ext = lambda p: os.path.splitext(p)[1][1:].lower()
full = lambda rel: os.path.join(ROOT, *rel.split('/'))
data = lambda name: os.path.join(ROOT, STORE, name)
log_path = lambda: data('moves.jsonl')
up = lambda rel: ['/'.join(rel.split('/')[:k]) for k in range(rel.count('/') + 1, 0, -1)]  # a/b/c -> a/b/c, a/b, a
made = lambda st: min(getattr(st, 'st_birthtime', st.st_mtime), st.st_mtime)


def rel_of(p): return os.path.relpath(p, ROOT).replace(os.sep, '/')


def hidden(e):
    return e.name.startswith('.') or e.name.lower() in JUNK or bool(WIN and e.stat(follow_symlinks=False).st_file_attributes & 6)


def load(path, default):
    try:
        with open(path, encoding='utf-8') as f: return json.load(f)
    except FileNotFoundError: return default


def store(path, value):
    """Written next to the old file and then swapped in, so a crash never leaves half a file."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path + '.tmp', 'w', encoding='utf-8') as f: json.dump(value, f, ensure_ascii=False)
    os.replace(path + '.tmp', path)


# ---------- choosing the folder ----------
def refuse(p):
    """Why this folder cannot be sorted, or None. Moving things around in these would break the computer."""
    p, low = os.path.realpath(p), lambda x: os.path.normcase(os.path.realpath(x))
    inside = lambda a, b: low(a) == low(b) or low(a).startswith(low(b).rstrip(os.sep) + os.sep)
    if not os.path.isdir(p): return 'This folder is not there.'
    if inside(HOME, p): return 'Pick a folder inside this one. Sorting all of it could break your computer.'
    system = [os.environ.get(k) for k in ('SystemRoot', 'ProgramFiles', 'ProgramFiles(x86)', 'ProgramData', 'APPDATA', 'LOCALAPPDATA')] if WIN else \
        ['/System', '/Library', '/Applications', '/usr', '/bin', '/sbin', '/etc', '/opt', '/boot', '/lib', '/dev', '/proc', '/sys', HOME + '/Library', HOME + '/.config', HOME + '/.local']
    if any(s and inside(p, s) and not inside(p, tempfile.gettempdir()) for s in system): return 'This folder belongs to the system or to your apps.'
    if {STORE} & set(p.split(os.sep)): return 'This folder belongs to Cosette.'
    if not os.access(p, os.W_OK): return 'You are not allowed to change this folder.'


def choose(p):
    global ROOT
    p = os.path.realpath(os.path.expanduser(p))
    if why := refuse(p): return why
    ROOT = p
    peek.cache_clear(); digest.cache_clear(); hopeless.clear()
    recent = os.path.join(CACHE, 'recent.json')
    store(recent, [p, *(r for r in load(recent, []) if r != p)][:8])


def folders(p):
    """The folders inside p, for the page where you pick one."""
    p = os.path.realpath(p or HOME)
    try: inside = sorted((e.name for e in os.scandir(p) if e.is_dir() and not e.is_symlink() and not hidden(e)), key=str.casefold)
    except OSError: inside = []
    quick = [os.path.join(HOME, n) for n in ('Desktop', 'Documents', 'Downloads', 'Pictures', 'Movies', 'Videos', 'Music')]
    drives = [f'{c}:\\' for c in 'DEFGHIJKLMNOPQRSTUVWXYZ'] if WIN else [os.path.join(d, n) for d in ('/Volumes', '/media/' + os.path.basename(HOME), '/run/media/' + os.path.basename(HOME)) if os.path.isdir(d) for n in os.listdir(d)]
    above = os.path.dirname(p)
    return {'path': p, 'up': above if above != p else None, 'why': refuse(p), 'folders': [{'n': n, 'p': os.path.join(p, n)} for n in inside],
            'quick': [q for q in quick + drives if os.path.isdir(q) and not os.path.islink(q)], 'recent': [r for r in load(os.path.join(CACHE, 'recent.json'), []) if os.path.isdir(r)]}


# ---------- looking at files ----------
def safe(rel):
    """Full path of something inside the folder, never outside it."""
    if not ROOT: raise PermissionError(rel)
    n = os.path.normpath(rel)
    if os.path.isabs(n) or os.path.splitdrive(n)[0] or n.split(os.sep)[0] in ('..', '.', STORE): raise PermissionError(rel)
    p = os.path.join(ROOT, n)
    if not os.path.realpath(p).startswith(os.path.realpath(ROOT).rstrip(os.sep) + os.sep): raise PermissionError(rel)
    return p


hopeless = set()  # files Quick Look could not draw: never wait for them twice


def can_draw(p):
    n = os.path.basename(p)
    return ext(p) in (THUMB if MAC else WEB) and not SECRET.search(n) and not n.startswith('~$')  # ~$ are leftovers from Office


@functools.lru_cache(maxsize=None)  # cleared whenever files move
def peek(rel, want):
    """What a folder holds: files, total size, types, dates, samples to show, and whether it looks like a program."""
    top, count, dirs, size, samples, kinds, times = safe(rel), 0, 0, 0, [], collections.Counter(), []
    for d, ds, fs in os.walk(top):
        ds.sort(); dirs += len(ds)
        fs = sorted(f for f in fs if not f.startswith('.'))
        here = rel_of(d)[len(rel):]
        for f in fs:
            try: st = os.lstat(os.path.join(d, f))
            except OSError: continue
            count += 1; size += st.st_size; times.append(made(st)); kinds[ext(f)] += 1
        if count > LIMIT: break
        if SKIP & set(here.split('/')) or '/.' in here: continue
        room = max(1, want - len(samples)) if d == top else 3
        samples += [rel_of(os.path.join(d, f)) for f in fs if can_draw(f)][:room]
    program = rel.endswith(('.xcarchive', '.app')) or any(PROGRAM & set(os.listdir(full(u))) for u in up(rel))
    return {'files': count, 'dirs': dirs, 'size': size, 'more': count > LIMIT, 'kinds': kinds.most_common(4), 'from': min(times, default=0), 'to': max(times, default=0), 'samples': samples[:want], 'program': program}


def things(ids):
    """The same details as ls, for chosen files and folders anywhere in the folder."""
    out = []
    for r in ids:
        p = safe(r)
        if not os.path.exists(p): continue
        s, d = os.stat(p), os.path.isdir(p)
        out.append({'id': r, 'n': os.path.basename(p), 'd': d, 's': s.st_size, 't': made(s), **(peek(r, 4) if d else {'pic': can_draw(r)})})
    return out


def ls(rel):
    out = []
    for e in os.scandir(safe(rel)):
        if hidden(e) or e.is_symlink(): continue
        s, r = e.stat(), f'{rel}/{e.name}'
        x = {'id': r, 'n': e.name, 'd': e.is_dir(), 's': s.st_size, 't': made(s)}
        if x['d']: x.update(peek(r, 4), lib=e.name in SKIP)
        else: x['pic'] = can_draw(r)
        out.append(x)
    return sorted(out, key=lambda x: (not x['d'], x['n'].casefold()))


def items():
    """What is left to sort: everything directly in the folder, except what Cosette put there itself."""
    out = []
    for e in os.scandir(ROOT):
        if hidden(e) or e.is_symlink() or e.name in (SORTED, BIN): continue
        try: s, d = e.stat(), e.is_dir()
        except OSError: continue
        out.append({'id': e.name, 'n': e.name, 'd': d, 't': made(s), 's': peek(e.name, 4)['size'] if d else s.st_size})
    return sorted(out, key=lambda x: x['n'].casefold())


def thumb(rel, size):
    p = safe(rel)
    if not can_draw(p) or not os.path.isfile(p): return None
    if not MAC or ext(p) == 'svg': return p  # no Quick Look, or it cuts the picture off: the browser shrinks it itself
    s, folder = os.stat(p), os.path.join(CACHE, 'pictures')
    out = os.path.join(folder, hashlib.sha1(f'{p}|{s.st_mtime}|{s.st_size}|{size}'.encode()).hexdigest() + '.png')
    if os.path.exists(out): return out
    if rel in hopeless: return None
    os.makedirs(folder, exist_ok=True)
    with drawing, tempfile.TemporaryDirectory(dir=folder) as tmp:
        try: subprocess.run(['qlmanage', '-t', '-s', str(size), '-o', tmp, p], capture_output=True, timeout=4)
        except subprocess.TimeoutExpired: hopeless.add(rel); return None
        drawn = [f for f in os.listdir(tmp) if f.endswith('.png')]
        if not drawn: hopeless.add(rel); return None
        os.replace(os.path.join(tmp, drawn[0]), out)
    return out


def show(p, reveal):
    if MAC: subprocess.run(['open', '-R', p] if reveal else ['open', p])
    elif WIN: subprocess.Popen(f'explorer /select,"{p}"') if reveal else os.startfile(p)
    else: subprocess.Popen(['xdg-open', os.path.dirname(p) if reveal else p])


# ---------- moving ----------
def plan(state):
    """List of (from, folder to put it in, name): only what the player decided, things inside folders first.
    The folder is None for something renamed that stays inside its own folder."""
    there = lambda m: {k: v for k, v in state.get(m, {}).items() if os.path.lexists(full(k))}
    dec, names = there('decisions'), there('names')
    ok = lambda n: isinstance(n, str) and n and not n.startswith('.') and not re.search(r'[<>"|?*/:\\\0]' if WIN else r'[/:\\\0]', n) and len(n.encode()) < 250
    inner, tops = [], []
    for rel in dict.fromkeys([*dec, *names]):
        own, to = rel.split('/')[-1], dec.get(rel)
        new = names[rel] if ok(names.get(rel)) else own
        if '/' not in rel:
            if to: tops.append((rel, to, new))
            continue
        above = next((dec[u] for u in up(rel)[1:] if u in dec), None)
        if to and to != above: inner.append((rel, to, new))
        elif above and new != own: inner.append((rel, None, new))
    return sorted(inner, key=lambda m: -m[0].count('/')) + tops


def same(a, b): return os.path.lexists(a) and os.path.lexists(b) and os.path.samestat(os.lstat(a), os.lstat(b))


def free(folder, name, src):
    base, e = os.path.splitext(name)
    n, k = name, 2
    # Changing only capital letters finds the file itself: that is not a clash.
    while os.path.lexists(p := os.path.join(folder, n)) and not same(p, src): n, k = f'{base} ({k}){e}', k + 1
    return p


@functools.lru_cache(maxsize=None)
def digest(rel, size, mtime):
    """Fingerprint of the contents. Size and date are only here so that a changed file is read again."""
    h = hashlib.sha256()
    with open(full(rel), 'rb') as f:
        while b := f.read(1 << 20): h.update(b)
    return h.hexdigest()


def fingerprint(x):
    try: return digest(*x)
    except OSError: return x[0]  # unreadable: equal to nothing but itself


def copies(state):
    """What to show in the Duplicates step: files that are kept more than once, and different things that
    would get the same name in the same place. Copies inside one folder, and parts of programs, are left alone."""
    dec, owner, sizes = state.get('decisions', {}), {}, collections.defaultdict(list)
    def look(rel):
        p, own = full(rel), next((u for u in up(rel) if u in dec), None)
        if rel.split('/')[-1].startswith('.') or os.path.islink(p) or not own or dec[own] == BIN: return
        try: st = os.stat(p)
        except OSError: return
        if st.st_size: owner[rel] = own; sizes[st.st_size].append((rel, st.st_size, st.st_mtime))
    for top in dict.fromkeys(k.split('/')[0] for k in dec):
        if os.path.isfile(full(top)): look(top)
        for d, ds, fs in os.walk(full(top)):
            if PROGRAM & {*ds, *fs} or d.endswith(('.app', '.xcarchive')): ds.clear(); continue
            ds[:] = [x for x in ds if not x.startswith('.') and x not in SKIP]
            for f in fs: look(rel_of(os.path.join(d, f)))
    todo = [x for v in sizes.values() if len(v) > 1 for x in v]
    with ThreadPoolExecutor(8) as pool: prints = dict(zip((x[0] for x in todo), pool.map(fingerprint, todo)))
    alike, named = collections.defaultdict(list), collections.defaultdict(list)
    for rel, h in prints.items(): alike[h].append(rel)
    for rel, to, name in plan(state):
        if to and to != BIN: named[f'{to}/{name}'.casefold()].append(rel)
    out = [('dup:' + h[:20], True, v) for h, v in alike.items() if len({owner[r] for r in v}) > 1]
    out += [('pair:' + hashlib.sha1(k.encode()).hexdigest()[:20], False, v) for k, v in named.items() if len({prints.get(r, r) for r in v}) > 1]
    return [{'id': i, 'same': same_, 'copies': things(sorted(v))} for i, same_, v in out]


def move(state):
    peek.cache_clear()
    # Folders to put together go last, when the folder they go into has arrived.
    merge, landed = state.get('merge', {}), {}
    moves = sorted(plan(state), key=lambda m: '/' not in m[0] and m[0] in merge)
    done, failed = 0, []
    # All destinations first, so a folder called Stickers never becomes the sub project Stickers.
    for to in {t for _, t, _ in moves if t}:
        if to.split('/')[0] not in (SORTED, BIN): raise PermissionError(to)
        os.makedirs(safe(to), exist_ok=True)
    os.makedirs(os.path.dirname(log_path()), exist_ok=True)
    with open(log_path(), 'a', encoding='utf-8') as log:
        for rel, to, name in moves:
            try:
                src, goal = safe(rel), (to, name.casefold())
                into, its = landed.get(merge.get(rel), (None, None))
                together = into and its == goal and os.path.isdir(src) and os.path.isdir(into) and os.listdir(src)
                for s, folder, n in [(os.path.join(src, c), into, c) for c in sorted(together)] if together else [(src, safe(to) if to else os.path.dirname(src), name)]:
                    dst = free(folder, n, s)
                    # Written before the move, so a crash can never leave a move without a record.
                    log.write(json.dumps([rel_of(s), rel_of(dst)], ensure_ascii=False) + '\n'); log.flush()
                    os.rename(s, dst)
                if together: os.rmdir(src)
                else: landed[rel] = dst, goal
                done += 1
            except OSError as e: failed.append(f'{rel}: {e.strerror or e}')
    return {'moved': done, 'failed': failed}


def undo():
    peek.cache_clear()
    if not os.path.exists(log_path()): return {'back': 0, 'failed': []}
    with open(log_path(), encoding='utf-8') as f: rows = [json.loads(l) for l in f if l.strip()]
    back, failed = 0, []
    for a, b in reversed(rows):
        src, dst = full(a), full(b)
        if not os.path.lexists(dst): continue
        if os.path.lexists(src) and not same(src, dst): failed.append(f'{a}: something is already there'); continue
        try: os.makedirs(os.path.dirname(src), exist_ok=True); os.rename(dst, src); back += 1
        except OSError as e: failed.append(f'{a}: {e.strerror or e}'); continue
        d = os.path.dirname(dst)
        while d != ROOT and not [f for f in os.listdir(d) if f != '.DS_Store']:
            if os.path.exists(os.path.join(d, '.DS_Store')): os.remove(os.path.join(d, '.DS_Store'))
            os.rmdir(d); d = os.path.dirname(d)
    if not failed: os.replace(log_path(), log_path() + time.strftime('.undone-%Y%m%d-%H%M%S'))
    return {'back': back, 'failed': failed}


# ---------- the page ----------
class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a): pass

    def send(self, body, kind='application/json', code=200, extra={}):
        if not isinstance(body, bytes): body = json.dumps(body, ensure_ascii=False).encode()
        self.send_response(code)
        for k, v in {'Content-Type': kind, 'Content-Length': str(len(body)), 'X-Content-Type-Options': 'nosniff', **extra}.items():
            self.send_header(k, v)
        self.end_headers(); self.wfile.write(body)

    def allowed(self):
        """Only this app's own page may talk to the server: not other websites, and not other people on this computer."""
        cookie = re.search(r'(?:^|; )cosette=([\w-]+)', self.headers.get('Cookie', ''))
        return self.headers.get('Host') in (f'127.0.0.1:{PORT}', f'localhost:{PORT}') and \
            self.headers.get('Sec-Fetch-Site', 'none') in ('same-origin', 'none') and bool(cookie) and hmac.compare_digest(cookie[1], KEY)

    def file(self, p, kind, extra={}):
        size, a, b, code = os.path.getsize(p), 0, None, 200
        m = re.match(r'bytes=(\d+)-(\d*)$', self.headers.get('Range', ''))
        if m: a, b, code = int(m[1]), int(m[2]) if m[2] else None, 206
        b = min(b if b is not None else size - 1, size - 1)
        if a > b and size: return self.send(b'', kind, 416, {'Content-Range': f'bytes */{size}'})
        self.send_response(code)
        # Browsers refuse to show a PDF inside a sandbox; their PDF viewer is already shut off from the page.
        box = {} if kind == 'application/pdf' else {'Content-Security-Policy': 'sandbox'}
        for k, v in {'Content-Type': kind, 'Content-Length': str(b - a + 1), 'Accept-Ranges': 'bytes', 'X-Content-Type-Options': 'nosniff', **box, **extra}.items():
            self.send_header(k, v)
        if m: self.send_header('Content-Range', f'bytes {a}-{b}/{size}')
        self.end_headers()
        with open(p, 'rb') as f:
            f.seek(a); left = b - a + 1
            while left > 0 and (c := f.read(min(1 << 18, left))): self.wfile.write(c); left -= len(c)

    def handle_safely(self, fn):
        try:
            if not self.allowed(): return self.send(b'Start Cosette again and use the page it opens.', 'text/plain; charset=utf-8', 403)
            fn()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError): pass
        except PermissionError: self.send({'error': 'You are not allowed to open this.'}, code=403)
        except (FileNotFoundError, NotADirectoryError): self.send({'error': 'This is not there any more.'}, code=404)

    def do_GET(self):
        u = urlparse(self.path)
        if u.path == '/' and hmac.compare_digest(parse_qs(u.query).get('key', [''])[0].encode(), KEY.encode()):  # the link from the start: remember the key, then hide it
            return self.send(b'', code=303, extra={'Location': '/', 'Set-Cookie': f'cosette={KEY}; HttpOnly; SameSite=Strict; Path=/'})
        self.handle_safely(self.get)

    def do_POST(self): self.handle_safely(self.post)

    def get(self):
        u = urlparse(self.path); q = {k: v[0] for k, v in parse_qs(u.query).items()}; rel = q.get('p', '')
        if u.path == '/':
            with open(os.path.join(HERE, 'index.html'), 'rb') as f: return self.send(f.read(), 'text/html; charset=utf-8', extra={'Cache-Control': 'no-store', 'X-Frame-Options': 'DENY'})
        if u.path == '/api/folders': return self.send(folders(rel))
        if u.path == '/api/data':
            about = {'system': 'mac' if MAC else 'windows' if WIN else 'linux'}
            if not ROOT: return self.send({**about, 'root': None})
            return self.send({**about, 'root': ROOT, 'items': items(), 'state': load(data('choices.json'), {}), 'canUndo': os.path.exists(log_path())})
        if not ROOT: return self.send({'error': 'Pick a folder first.'}, code=409)
        if u.path == '/api/ls': return self.send(ls(rel))
        if u.path == '/api/peek': return self.send(peek(rel, 24))
        if u.path == '/api/text':
            p = safe(rel)
            if ext(p) not in TEXT or SECRET.search(os.path.basename(p)): return self.send(None)
            with open(p, 'rb') as f: return self.send(f.read(30000).decode('utf-8', 'replace'))
        if u.path == '/api/kind': return self.send(subprocess.run(['file', '-b', '--', safe(rel)], capture_output=True, text=True, timeout=5).stdout.split(',')[0].strip()[:60])
        if u.path == '/api/zip':
            try:
                with zipfile.ZipFile(safe(rel)) as z: return self.send([n for n in z.namelist() if not n.startswith('__MACOSX')][:200])
            except zipfile.BadZipFile: return self.send([])
        if u.path == '/api/copies': return self.send(copies(load(data('choices.json'), {})))
        if u.path == '/api/plan':
            moves = plan(load(data('choices.json'), {}))
            return self.send({'counts': collections.Counter('Renamed, staying in their folder' if t is None else 'No project' if t.startswith(f'{SORTED}/No project/') else t for _, t, _ in moves), 'total': len(moves), 'renamed': sum(n != r.split('/')[-1] for r, _, n in moves)})
        if u.path == '/thumb':
            t = thumb(rel, 1600 if q.get('big') else 400)
            return self.file(t, mimetypes.guess_type(t)[0] or 'image/png', {'Cache-Control': 'max-age=86400'}) if t else self.send(b'', 'text/plain', 404)
        if u.path == '/raw' and ext(rel) in RAW: return self.file(safe(rel), mimetypes.guess_type(rel)[0] or 'application/octet-stream')
        self.send({'error': 'not found'}, code=404)

    def post(self):
        if self.headers.get('Content-Type') != 'application/json': return self.send({'error': 'bad request'}, code=400)
        body = json.loads(self.rfile.read(int(self.headers.get('Content-Length', 0))))
        with lock:
            if self.path == '/api/choose':
                why = choose(body['p'])
                return self.send({'error': why} if why else {'ok': 1}, code=400 if why else 200)
            # A tab that still shows another folder must never save or move here.
            if not ROOT or body.get('root') != ROOT: return self.send({'error': 'another folder is open'}, code=409)
            if self.path == '/api/state':
                if load(data('choices.json'), {}).get('rev', 0) != body['state']['rev'] - 1: return self.send({'error': 'changed in another tab'}, code=409)
                store(data('choices.json'), body['state'])
                return self.send({'ok': 1})
            if self.path == '/api/things': return self.send(things(body['ids']))
            if self.path == '/api/open':
                p = safe(body['p'])
                show(p, body.get('reveal') or ext(p) not in OPEN or not os.path.isfile(p))
                return self.send({'ok': 1})
            if self.path == '/api/move': return self.send(move(load(data('choices.json'), {})))
            if self.path == '/api/undo': return self.send(undo())
        self.send({'error': 'not found'}, code=404)


def serve():
    """The usual port, or any free one if something else is using it."""
    global PORT
    try: server = ThreadingHTTPServer(('127.0.0.1', PORT), Handler)
    except OSError: server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    PORT = server.server_port
    return server, f'http://127.0.0.1:{PORT}/?key={KEY}'


def tidy():
    """Small pictures that were not needed for two weeks are drawn again when needed."""
    folder = os.path.join(CACHE, 'pictures')
    for e in os.scandir(folder) if os.path.isdir(folder) else ():
        if e.is_file() and e.stat().st_mtime < time.time() - 14 * 86400: os.remove(e.path)


def main():
    a = argparse.ArgumentParser(prog='cosette', description='Sort a messy folder one thing at a time, in your browser.')
    a.add_argument('folder', nargs='?', help='the folder to sort (you can also pick it in the browser)')
    a.add_argument('--undo', action='store_true', help='put everything in the folder back where it was')
    a.add_argument('--no-browser', action='store_true', help='only print the link')
    a.add_argument('--version', action='version', version=VERSION)
    o = a.parse_args()
    if o.undo and not o.folder: a.error('--undo needs a folder')
    if o.folder and (why := choose(o.folder)): a.error(why)
    if o.undo:
        r = undo(); print(f"{r['back']} put back.", *r['failed'], sep='\n'); return
    tidy()
    server, url = serve()
    print(f'Cosette is open in your browser. If not, open this link:\n{url}\n\nKeep this window open while you sort. Close it to stop; your progress is saved.', flush=True)
    if not o.no_browser: webbrowser.open(url)
    try: server.serve_forever()
    except KeyboardInterrupt: pass


if __name__ == '__main__': main()
