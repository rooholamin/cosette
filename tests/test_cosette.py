"""Moves real files, but only in a temporary folder. Run: python -m unittest"""
import http.client, json, os, sys, tempfile, threading, unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from cosette import __main__ as k

F, L, P, X = 'Sorted/F', 'Sorted/L', 'Sorted/Home', 'To delete'


class Base(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory(); self.addCleanup(t.cleanup)
        base = os.path.realpath(t.name)
        k.CACHE, k.ROOT = os.path.join(base, 'cache'), os.path.join(base, 'Mess')
        os.makedirs(k.ROOT); k.peek.cache_clear(); k.digest.cache_clear()

    def write(self, files):
        for f, body in files.items():
            os.makedirs(os.path.dirname(k.full(f)), exist_ok=True)
            with open(k.full(f), 'w') as h: h.write(body)

    def tree(self):
        out = {}
        for d, _, fs in os.walk(k.ROOT):
            for f in fs:
                if k.STORE not in d:
                    with open(os.path.join(d, f)) as h: out[k.rel_of(os.path.join(d, f))] = h.read()
        return out


class Moving(Base):
    def setUp(self):
        super().setUp()
        self.write({f: f for f in ('a.png', 'Mix/keep.txt', 'Mix/other.txt', 'Mix/sub/x.txt', 'Mix/sub/y.txt', 'Later/z.txt', 'Card/id.jpg', 'left.txt')})
        self.before = self.tree()

    def back(self):
        r = k.undo()
        self.assertEqual(r['failed'], []); self.assertEqual(self.tree(), self.before); self.assertFalse(os.path.exists(k.full('Sorted')))
        return r['back']

    def test_move_and_undo(self):
        r = k.move({'decisions': {'a.png': F, 'Mix': F, 'Mix/other.txt': L, 'Mix/keep.txt': F, 'Mix/sub': L, 'Mix/sub/x.txt': P, 'Mix/sub/y.txt': L, 'Later/z.txt': X, 'Card': P}})
        self.assertEqual(r, {'moved': 7, 'failed': []})
        # Later was never decided, so only the file taken out of it moves; left.txt was never decided, so it stays.
        self.assertEqual(set(self.tree()), {F + '/a.png', F + '/Mix/keep.txt', L + '/other.txt', L + '/sub/y.txt', P + '/x.txt', P + '/Card/id.jpg', X + '/z.txt', 'left.txt'})
        self.assertEqual([i['id'] for i in k.items()], ['Later', 'left.txt'])
        self.assertEqual(self.back(), 7)

    def test_undo_still_works_after_the_folder_was_moved(self):
        k.move({'decisions': {'a.png': F, 'Mix': X}})
        new = k.ROOT + ' somewhere else'; os.rename(k.ROOT, new); k.ROOT = new
        self.assertEqual(self.back(), 2)

    def test_folder_and_sub_project_with_the_same_name(self):
        k.move({'decisions': {'Mix': F, 'left.txt': F + '/Mix'}})
        self.assertTrue(os.path.exists(k.full(F + '/Mix/left.txt')) and os.path.exists(k.full(F + '/Mix (2)/keep.txt')))
        self.back()

    def test_rename(self):
        r = k.move({'decisions': {'Mix': F, 'a.png': F, 'Mix/other.txt': P}, 'names': {
            'Mix': 'Blend', 'a.png': '../bad.png', 'Mix/other.txt': 'moved.txt', 'Mix/keep.txt': 'KEEP.txt', 'Mix/sub/x.txt': 'y.txt', 'Mix/sub': 'deep', 'left.txt': 'never.txt'}})
        self.assertEqual(r, {'moved': 6, 'failed': []})
        # KEEP.txt only changes capitals; y.txt was taken; left.txt was never decided, so it keeps its name.
        self.assertEqual({x for x in self.tree() if not x.startswith(('Later', 'Card'))}, {F + '/a.png', P + '/moved.txt', F + '/Blend/KEEP.txt', F + '/Blend/deep/y (2).txt', F + '/Blend/deep/y.txt', 'left.txt'})
        self.assertEqual(self.back(), 6)

    def test_never_outside_the_folder(self):
        for bad in ('../x', '/etc/passwd', 'Mix/../../x', '.cosette/choices.json', '.', os.path.abspath(os.sep)):
            with self.assertRaises(PermissionError, msg=bad): k.safe(bad)
        for to in ('../out', 'Mix', '.cosette'):
            with self.assertRaises(PermissionError, msg=to): k.move({'decisions': {'a.png': to}})
        self.assertEqual(self.tree(), self.before)

    @unittest.skipIf(k.WIN, 'links need extra rights on Windows')
    def test_links_are_not_followed(self):
        os.symlink('/etc', k.full('link'))
        with self.assertRaises(PermissionError): k.safe('link/hosts')
        self.assertNotIn('link', [i['id'] for i in k.items()])


class Duplicates(Base):
    def test_find_and_put_together(self):
        self.write({'one.txt': 'same', 'one copy.txt': 'same', 'Pack/in.txt': 'same', 'Pack/in 2.txt': 'same', 'gone.txt': 'same', 'A1/p.txt': 'p1', 'A1/q.txt': 'q', 'A2/p.txt': 'p22', 'A2/deep/r.txt': 'r',
                    'web1/package.json': 'pk', 'web2/package.json': 'pk', 'T/t.txt': 'twin', 'T/u.txt': 'twin'})
        before = self.tree()
        st = {'names': {'A1': 'Ari', 'A2': 'ari'}, 'decisions': {'one.txt': F, 'one copy.txt': P, 'Pack': F, 'gone.txt': X, 'A1': P, 'A2': P, 'web1': F, 'web2': L, 'T': P}}
        got = sorted((c['same'], [x['id'] for x in c['copies']]) for c in k.copies(st))
        # gone.txt is deleted, the webs are programs and the twins are in one folder: none of them is shown.
        self.assertEqual(got, [(False, ['A1', 'A2']), (True, ['Pack/in 2.txt', 'Pack/in.txt', 'one copy.txt', 'one.txt'])])
        st['decisions']['Pack/in.txt'] = X; st['merge'] = {'A2': 'A1', 'web2': 'web1'}
        self.assertEqual(k.move(st)['failed'], [])
        got = {a: b for a, b in self.tree().items() if a.startswith((P, X)) or 'web' in a}
        # The two web folders go to different projects, so they are never put together.
        self.assertEqual(got, {P + '/Ari/p.txt': 'p1', P + '/Ari/p (2).txt': 'p22', P + '/Ari/q.txt': 'q', P + '/Ari/deep/r.txt': 'r', P + '/one copy.txt': 'same', P + '/T/t.txt': 'twin', P + '/T/u.txt': 'twin',
                               X + '/gone.txt': 'same', X + '/in.txt': 'same', F + '/web1/package.json': 'pk', L + '/web2/package.json': 'pk'})
        self.assertEqual(k.undo()['failed'], []); self.assertEqual(self.tree(), before)


class Page(Base):
    def setUp(self):
        super().setUp()
        self.write({'a.txt': 'hello', 'my password.txt': 'hunter2', 'b.pdf': '%PDF'})
        self.server, self.url = k.serve(); threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close); self.addCleanup(self.server.shutdown)
        self.cookie = {'Cookie': 'cosette=' + k.KEY}

    def ask(self, path, body=None, headers=None):
        c = http.client.HTTPConnection('127.0.0.1', k.PORT, timeout=10)
        h = self.cookie if headers is None else headers
        if body is None: c.request('GET', path, headers=h)
        else: c.request('POST', path, json.dumps(body), {'Content-Type': 'application/json', **h})
        r = c.getresponse(); raw = r.read(); c.close()
        return r.status, (json.loads(raw) if r.getheader('Content-Type') == 'application/json' and raw else raw), r

    def test_only_its_own_page_gets_in(self):
        for h in ({}, {'Cookie': 'cosette=wrong'}, {**self.cookie, 'Host': 'evil.example'}, {**self.cookie, 'Sec-Fetch-Site': 'cross-site'}):
            for path in ('/', '/api/data', '/api/folders', '/api/text?p=a.txt'): self.assertEqual(self.ask(path, headers=h)[0], 403, (h, path))
            self.assertEqual(self.ask('/api/move', {'root': k.ROOT}, h)[0], 403)
        self.assertEqual(self.ask('/?key=wrong', headers={})[0], 403)
        s, _, r = self.ask('/?key=' + k.KEY, headers={}); self.assertEqual((s, r.getheader('Location')), (303, '/')); self.assertIn('HttpOnly', r.getheader('Set-Cookie'))

    def test_pages(self):
        self.assertIn(b'<title>Cosette</title>', self.ask('/')[1])
        self.assertEqual([i['id'] for i in self.ask('/api/data')[1]['items']], ['a.txt', 'b.pdf', 'my password.txt'])
        self.assertEqual(self.ask('/api/text?p=a.txt')[1], 'hello')
        self.assertIsNone(self.ask('/api/text?p=my%20password.txt')[1])
        self.assertEqual(self.ask('/raw?p=b.pdf')[1], b'%PDF')
        self.assertEqual(self.ask('/raw?p=..%2F..%2Fx.pdf')[0], 403)
        self.assertIn('Mess', [f['n'] for f in self.ask('/api/folders?p=' + os.path.dirname(k.ROOT).replace('\\', '%5C').replace(' ', '%20'))[1]['folders']])

    def test_save_and_move(self):
        st = {'rev': 1, 'decisions': {'a.txt': F}}
        self.assertEqual(self.ask('/api/state', {'root': k.ROOT, 'state': st})[0], 200)
        self.assertEqual(self.ask('/api/state', {'root': k.ROOT, 'state': st})[0], 409)       # saved by another tab in between
        self.assertEqual(self.ask('/api/move', {'root': k.ROOT + 'x'})[0], 409)               # a tab that shows another folder
        self.assertEqual(self.ask('/api/plan')[1], {'counts': {F: 1}, 'total': 1, 'renamed': 0})
        self.assertEqual(self.ask('/api/move', {'root': k.ROOT})[1], {'moved': 1, 'failed': []})
        self.assertIn(F + '/a.txt', self.tree())
        self.assertEqual(self.ask('/api/undo', {'root': k.ROOT})[1]['back'], 1)

    def test_choosing(self):
        old = k.ROOT
        for bad in (k.HOME, os.path.dirname(k.HOME), os.environ.get('SystemDrive', '') + os.sep, os.environ.get('SystemRoot', '/usr/bin'), old + '-nope'):
            self.assertEqual(self.ask('/api/choose', {'p': bad})[0], 400, bad)
        self.assertEqual(k.ROOT, old)
        new = os.path.join(os.path.dirname(old), 'Other'); os.makedirs(new)
        self.assertEqual(self.ask('/api/choose', {'p': new})[0], 200); self.assertEqual(self.ask('/api/data')[1]['root'], new)


if __name__ == '__main__': unittest.main()
