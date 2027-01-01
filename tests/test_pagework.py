"""Blacking out, comparing, passwords and pictures, without a window."""
import os
import re
import shutil
import tempfile
import unittest
import zlib

import pypdf
from PIL import Image

import maps
import test_document

import annots
import docfile
import pagework
import pdfdoc

paper = test_document.paper


def everything(path):
    """Every byte a curious reader could get at: the file as it is, and each stream unpacked."""
    data = open(path, 'rb').read()
    out = [data]
    for m in re.finditer(rb'stream\r?\n', data):
        try:
            out.append(zlib.decompressobj().decompress(data[m.end():]))
        except zlib.error:
            pass
    return b'\n'.join(out)


class PageWork(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.home, True)

    def path(self, name):
        return os.path.join(self.home, name)

    def open(self, path, **k):
        d = docfile.Document(path, **k)
        self.addCleanup(d.close)
        return d

    def box_of(self, d, n, word):
        p = d.pages[n]
        return next(b for w, b in pagework.words_on(d.doc(p), p.index) if word in w)

    def test_black_out_leaves_nothing(self):
        for turn in (0, 90):
            path = paper(self.path('a%d.pdf' % turn), 3, turn=turn)
            self.assertIn(b'secret2', everything(path))
            d = self.open(path)
            p = d.pages[1]
            box = self.box_of(d, 1, 'secret2')
            d.checkpoint()
            d.on_page(p).append(annots.new('redact', box=box))
            d.on_page(p).append(annots.new('text', text='a comment', size=12, box=[100, 400, 200, 420]))
            uid, out = pagework.black_out(d, p)
            self.assertEqual([w for w, _ in out], ['secret2'])
            self.assertEqual([p.uid for p in d.pages].index(uid), 1)
            d.save()
            self.assertEqual(d.undo_stack, [])
            raw = everything(path)
            self.assertNotIn(b'secret2', raw)
            self.assertIn(b'secret1', raw)
            r = pypdf.PdfReader(path)
            text = r.pages[1].extract_text()
            self.assertIn('words here', text)               # the rest can still be searched
            self.assertNotIn('secret2', text)
            again = pdfdoc.Doc(path)
            self.addCleanup(again.close)
            mid = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
            self.assertEqual(again.render(1, 1, (mid[0] - 2, mid[1] - 2, mid[0] + 2, mid[1] + 2)).getextrema(), ((0, 0),) * 3)
            self.assertEqual(again.size(1), pdfdoc.Doc(self.path('a%d.pdf' % turn)).size(1))
            # and it can be worked on again
            d.on_page(d.pages[1]).append(annots.new('rect', box=[10, 10, 50, 50]))
            d.save()
            self.assertEqual(len(pypdf.PdfReader(path).pages[1]['/Annots']), 1)
            self.assertNotIn(b'secret2', everything(path))

    def test_only_page_and_what_is_left_behind(self):
        path = paper(self.path('one.pdf'), 1)
        w = pypdf.PdfWriter(clone_from=path)
        w.add_metadata({'/Title': 'About secret1'})
        w.add_outline_item('secret1 chapter', 0)
        w.write(path)
        d = self.open(path)
        d.on_page(d.pages[0]).append(annots.new('redact', box=self.box_of(d, 0, 'secret1')))
        _, out = pagework.black_out(d, d.pages[0])
        self.assertEqual(pagework.left_behind(d, pagework.phrases(out)), [])
        d.save()
        self.assertNotIn(b'secret1', everything(path))
        path = paper(self.path('two.pdf'), 2)
        w = pypdf.PdfWriter(clone_from=path)
        w.add_metadata({'/Title': 'About secret1'})
        w.add_outline_item('secret1 chapter', 0)
        w.write(path)
        d = self.open(path)
        d.on_page(d.pages[0]).append(annots.new('redact', box=self.box_of(d, 0, 'secret1')))
        _, out = pagework.black_out(d, d.pages[0])
        self.assertEqual({where for _, where in pagework.left_behind(d, pagework.phrases(out))}, {'the document details', 'a bookmark'})

    def test_a_filled_form_is_blacked_out_too(self):
        path = paper(self.path('f.pdf'), 2, form=True)
        d = self.open(path)
        w = next(w for w in d.widgets(d.pages[0]) if w['kind'] == 'text')
        d.fields[w['name']] = 'Hidden Person'
        d.save()
        self.assertIn(b'Hidden Person', everything(path))
        d.on_page(d.pages[0]).append(annots.new('redact', box=w['rect']))
        pagework.black_out(d, d.pages[0])
        d.save()
        self.assertNotIn(b'Hidden Person', everything(path))

    def test_compare(self):
        a, b = self.open(paper(self.path('a.pdf'), 4)), self.open(paper(self.path('b.pdf'), 4))
        data, notes, total = pagework.compare(a, b)
        self.assertEqual((notes, total), ({}, 0))
        import pagedit
        p = b.pages[0]
        item = next(i for i in pagedit.Editor(b.doc(p), 0).items() if 'secret1' in i.get('text', ''))
        b.edit(p, {'op': 'line', 'n': item['n'], 'text': item['text'].replace('secret1', 'plain')})
        b.remove({b.pages[2].uid})
        data, notes, total = pagework.compare(a, b)
        self.assertEqual(sorted(notes), [0, 2])
        self.assertIn('Was "secret1', notes[0][0][1])
        self.assertIn('plain', notes[0][0][1])
        self.assertIn('taken out', notes[2][0][1])
        d = docfile.Document('Comparison.pdf', blank=data)
        self.addCleanup(d.close)
        self.assertEqual(len(d.pages), 4)
        self.assertTrue(d.untitled)
        colors = d.doc(d.pages[0]).render(0, 1, [0, 0, 300, 150]).getcolors(100000)
        self.assertTrue(any(r > 200 and g < 90 and b < 90 for _, (r, g, b) in colors) and any(b > 190 and r < 90 for _, (r, g, b) in colors))

    def test_passwords(self):
        path, out = paper(self.path('p.pdf')), self.path('locked.pdf')
        d = self.open(path)
        docfile.write_checked(out, pagework.protect(d.build(), 'open me', 'owner', printing=False), 4, 'open me')
        with self.assertRaises(pdfdoc.NeedPassword):
            docfile.Document(out)
        user = self.open(out, password='open me')
        self.assertFalse(user.can_print)
        self.assertTrue(user.locked)
        self.assertFalse(pagework.may_unlock(user.sources[0]))
        with self.assertRaises(ValueError):
            pagework.unprotected(user.sources[0])
        owner = self.open(out, password='owner')
        self.assertTrue(pagework.may_unlock(owner.sources[0]))
        docfile.write_checked(self.path('free.pdf'), pagework.unprotected(owner.sources[0]), 4)
        free = self.open(self.path('free.pdf'))
        self.assertFalse(free.locked)
        self.assertIn('secret1', free.doc(free.pages[0]).textpage(0).get_text_range())

    def test_pictures_become_pages(self):
        Image.new('RGB', (800, 400), 'red').save(self.path('wide.png'))
        Image.new('RGBA', (400, 800), (0, 0, 255, 0)).save(self.path('tall.png'))
        target = self.path('all.pdf')
        self.assertEqual(docfile.combine([self.path('wide.png'), paper(self.path('p.pdf'), 2), self.path('tall.png')], target), 4)
        d = pdfdoc.Doc(target)
        self.addCleanup(d.close)
        self.assertEqual([tuple(round(v) for v in d.size(i)) for i in (0, 3)], [(792, 396), (396, 792)])
        self.assertEqual(d.render(3, 0.1, d.rect(3)).getpixel((5, 5)), (255, 255, 255))

    def test_printed_scale(self):
        for text, n in (('Scale 1:20,000 NAD83', 20000), ('1 : 5000', 5000), ('at 11:30 on 1:10', 10), ('1:5,000 and 1:20,000', None), ('none', None)):
            self.assertEqual(pagework.printed_scale(text), n, text)


if __name__ == '__main__':
    unittest.main()
