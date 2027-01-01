"""The document side: comments, pages, forms and saving, checked with other PDF code than the one that wrote them."""
import base64
import io
import os
import shutil
import tempfile
import unittest

import pypdf
from PIL import Image, ImageChops
from pypdf.generic import (ArrayObject, BooleanObject, DictionaryObject, FloatObject, NameObject, NumberObject, TextStringObject)

import annots
import docfile
import maps
import pdfdoc
import pdfsave

N = NameObject


def paper(path, pages=4, turn=0, form=False):
    """A plain document: a line of text on each page, bookmarks, a link, and a small form on page 1."""
    w = pypdf.PdfWriter()
    font = w._add_object(DictionaryObject({N('/Type'): N('/Font'), N('/Subtype'): N('/Type1'), N('/BaseFont'): N('/Helvetica'), N('/Encoding'): N('/WinAnsiEncoding')}))
    for i in range(pages):
        page = w.add_blank_page(612, 792)
        page[N('/Resources')] = DictionaryObject({N('/Font'): DictionaryObject({N('/F1'): font})})
        text = b'BT /F1 18 Tf 72 700 Td (Page %d secret%d words here) Tj 0 -40 Td (Second line of page %d) Tj ET' % (i + 1, i + 1, i + 1)
        page[N('/Contents')] = pdfsave._stream(w, text)
        if turn:
            page[N('/Rotate')] = NumberObject(turn)
    for i in range(pages):
        w.add_outline_item('Part %d' % (i + 1), i)
    if form:
        fields = ArrayObject()
        page = w.pages[0]
        page[N('/Annots')] = ArrayObject()

        def add(**items):
            d = DictionaryObject({N('/Type'): N('/Annot'), N('/Subtype'): N('/Widget'), N('/F'): NumberObject(4)})
            d.update({N('/' + k): v for k, v in items.items()})
            ref = w._add_object(d)
            page['/Annots'].append(ref)
            fields.append(ref)
        add(FT=N('/Tx'), T=TextStringObject('who'), Rect=pdfsave._numbers((72, 500, 300, 520)), DA=TextStringObject('/Helv 11 Tf 0 g'))
        mark = lambda on: pdfsave._stream(w, b'0 0 12 12 re f' if on else b'', Type=N('/XObject'), Subtype=N('/Form'), BBox=pdfsave._numbers((0, 0, 12, 12)))
        add(FT=N('/Btn'), T=TextStringObject('ok'), Rect=pdfsave._numbers((72, 460, 84, 472)), AS=N('/Off'),
            AP=DictionaryObject({N('/N'): DictionaryObject({N('/On'): mark(True), N('/Off'): mark(False)})}))
        w._root_object[N('/AcroForm')] = DictionaryObject({N('/Fields'): fields, N('/DR'): DictionaryObject({N('/Font'): DictionaryObject({N('/Helv'): font})}),
                                                           N('/DA'): TextStringObject('/Helv 11 Tf 0 g')})
    with open(path, 'wb') as handle:
        w.write(handle)
    return path


def one_of_each():
    buf = io.BytesIO()
    Image.new('RGBA', (20, 10), (0, 90, 200, 255)).save(buf, 'PNG')
    return [annots.new('highlight', 'Al', color='#ffe600', rects=[[72, 76, 200, 96]]), annots.new('underline', rects=[[72, 116, 200, 136]]),
            annots.new('strike', rects=[[210, 116, 260, 136]]), annots.new('note', 'Al', color='#ffe600', text='Check this', pts=[[300, 80]]),
            annots.new('text', text='Typed (words) \\ here\nand here', size=12, box=[72, 200, 220, 240]),
            annots.new('text', text='Łódź ≥ 5', size=14, box=[300, 200, 420, 224], turn=90),
            annots.new('pen', strokes=[[[72, 300], [90, 320], [120, 300]], [[130, 300], [150, 310]]]), annots.new('line', pts=[[200, 300], [300, 330]]),
            annots.new('arrow', pts=[[320, 330], [420, 300]]), annots.new('rect', box=[72, 360, 160, 400]),
            annots.new('ellipse', fill='#ddeeff', box=[200, 360, 300, 400]), annots.new('stamp', text='APPROVED', sub='Al 2027-01-01', box=[72, 430, 232, 480]),
            annots.new('sign', color='#1a3a8a', ink=[[[0, 0.5], [0.5, 0], [1, 1]]], box=[300, 430, 420, 480]),
            annots.new('image', data=base64.b64encode(buf.getvalue()).decode(), box=[450, 430, 530, 470])]


class Documents(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, True)

    def path(self, name):
        return os.path.join(self.dir, name)

    def open(self, path, **k):
        d = docfile.Document(path, **k)
        self.addCleanup(d.close)
        return d

    def words(self, path):
        return [p.extract_text() for p in pypdf.PdfReader(path).pages]

    def test_comments_save_and_come_back(self):
        for turn in (0, 90, 180, 270):
            src = paper(self.path('a%d.pdf' % turn), 2, turn)
            before = open(src, 'rb').read()
            d = self.open(src)
            d.checkpoint()
            d.on_page(d.pages[0]).extend(one_of_each())
            self.assertTrue(d.dirty)
            shown = d.sources[0].render(0, 1, d.sources[0].rect(0))
            annots.draw(shown, d.on_page(d.pages[0]), 1, (0, 0))
            out = self.path('b%d.pdf' % turn)
            d.save(out)
            self.assertFalse(d.dirty)
            self.assertTrue(open(out, 'rb').read().startswith(before))      # nothing in the file was rewritten
            kinds = [str(a.get_object()['/Subtype']) for a in pypdf.PdfReader(out).pages[0]['/Annots']]
            self.assertEqual(kinds, ['/Highlight', '/Underline', '/StrikeOut', '/Text', '/FreeText', '/FreeText', '/Ink', '/Line', '/Line', '/Square',
                                     '/Circle', '/Stamp', '/Stamp', '/Stamp'])
            plain = pdfdoc.Doc(out)
            other = plain.render(0, 1, plain.rect(0))                       # as any PDF reader would show it
            plain.close()
            diff = ImageChops.difference(shown.convert('L'), other.convert('L')).resize((shown.width // 6, shown.height // 6), Image.Resampling.BOX)
            self.assertLess(diff.getextrema()[1], 110, 'turned %d' % turn)
            again = self.open(out)
            back = again.on_page(again.pages[0])
            self.assertEqual(back, d.on_page(d.pages[0]))
            self.assertEqual((again.notes(again.pages[0]), again.dirty), ([], False))
            back.pop()
            again.save()
            self.assertEqual(len(pypdf.PdfReader(out).pages[0]['/Annots']), 13)

    def test_moved_elsewhere_is_not_ours_any_more(self):
        d = self.open(paper(self.path('a.pdf'), 1))
        d.on_page(d.pages[0]).append(annots.new('rect', box=[72, 360, 160, 400]))
        d.save()
        w = pypdf.PdfWriter(clone_from=self.path('a.pdf'))
        a = w.pages[0]['/Annots'][0].get_object()
        a[N('/Rect')] = pdfsave._numbers([float(v) + 50 for v in a['/Rect']])
        w.write(self.path('b.pdf'))
        b = self.open(self.path('b.pdf'))
        self.assertEqual((len(b.notes(b.pages[0])), b.on_page(b.pages[0])), (1, []))
        b.checkpoint()
        b.gone.add((0, 0, 0))
        b.sync_hidden(b.pages[0])
        b.save()
        self.assertEqual(len(pypdf.PdfReader(self.path('b.pdf')).pages[0]['/Annots']), 0)

    def test_pages(self):
        d = self.open(paper(self.path('a.pdf'), 4, form=True))
        other = paper(self.path('o.pdf'), 2)
        uid = [p.uid for p in d.pages]
        d.on_page(d.pages[2]).append(annots.new('note', text='stay', pts=[[100, 100]]))
        d.checkpoint()
        d.remove({uid[1]})
        d.insert_file(other, 1)
        d.insert_blank(0, (612, 792))
        d.reorder({uid[3]}, 0)
        d.turn({uid[2]}, 90)
        d.save(self.path('b.pdf'))
        got = self.words(self.path('b.pdf'))
        self.assertEqual([t.split('\n')[0] for t in got], ['Page 4 secret4 words here', '', 'Page 1 secret1 words here', 'Page 1 secret1 words here',
                                                          'Page 2 secret2 words here', 'Page 3 secret3 words here'])
        r = pypdf.PdfReader(self.path('b.pdf'))
        self.assertEqual((r.pages[5]['/Rotate'], r.pages[5]['/Annots'][0]['/Contents']), (90, 'stay'))
        self.assertTrue(d.undo())
        self.assertEqual([p.uid for p in d.pages], uid)

    def test_a_removed_page_is_really_gone(self):
        d = self.open(paper(self.path('a.pdf'), 3, form=True))
        d.remove({d.pages[1].uid})
        d.save(self.path('b.pdf'))
        r = pypdf.PdfReader(self.path('b.pdf'))
        seen = b''
        for n in range(1, r.trailer['/Size']):
            try:
                o = r.get_object(n)
            except Exception:
                continue
            if hasattr(o, 'get_data'):
                seen += o.get_data()
        self.assertIn(b'secret1', seen)
        self.assertNotIn(b'secret2', seen)
        one = self.path('one.pdf')
        d.save(one, pages=[d.pages[1]])
        self.assertEqual([t.split()[1] for t in self.words(one)], ['3'])
        self.assertNotIn('/Fields', str(pypdf.PdfReader(one).get_fields() or ''))

    def test_form(self):
        d = self.open(paper(self.path('a.pdf'), 2, form=True))
        who, ok = d.widgets(d.pages[0])
        self.assertEqual((who['kind'], ok['kind'], ok['on']), ('text', 'check', '/On'))
        d.fields.update({'who': 'Justin (GIS)', 'ok': '/On'})
        d.save()
        got = pypdf.PdfReader(self.path('a.pdf')).get_fields()
        self.assertEqual((got['who']['/V'], got['ok']['/V']), ('Justin (GIS)', '/On'))
        show = pdfdoc.Doc(self.path('a.pdf'), forms=True)
        pic = show.render(0, 2, (72, 272, 300, 332)).convert('L')
        show.close()
        self.assertLess(pic.crop((0, 0, 200, 40)).getextrema()[0], 100)     # the name shows
        self.assertLess(pic.crop((4, 100, 20, 116)).getextrema()[0], 50)    # so does the tick

    def test_a_map_keeps_its_place(self):
        import geo
        src = maps.geopdf(self.path('m.pdf'))
        d = self.open(src)
        d.on_page(d.pages[0]).append(annots.new('text', text='Hi', size=12, box=[50, 50, 90, 70]))
        d.save(self.path('n.pdf'))
        a, b = pdfdoc.Doc(src), pdfdoc.Doc(self.path('n.pdf'))
        self.addCleanup(a.close)
        self.addCleanup(b.close)
        self.assertEqual(a.viewports(0), b.viewports(0))
        self.assertEqual(len(geo.read_page_georefs(a, 0)), len(geo.read_page_georefs(b, 0)))

    def test_passwords(self):
        w = pypdf.PdfWriter(clone_from=paper(self.path('a.pdf'), 1))
        w.encrypt('open sesame', algorithm='RC4-128')
        w.write(self.path('p.pdf'))
        with self.assertRaises(pdfdoc.NeedPassword):
            docfile.Document(self.path('p.pdf'))
        d = self.open(self.path('p.pdf'), password='open sesame')
        self.assertTrue(d.locked)
        self.assertRaises(ValueError, d.save)

    def test_combine(self):
        a, b = paper(self.path('a.pdf'), 2), paper(self.path('b.pdf'), 1)
        self.assertEqual(docfile.combine([a, b], self.path('c.pdf')), 3)
        self.assertEqual([o['/Title'] for o in pypdf.PdfReader(self.path('c.pdf')).outline if not isinstance(o, list)], ['a', 'b'])

    def test_places_match_the_page(self):
        for turn in (0, 90, 180, 270):
            d = pdfdoc.Doc(paper(self.path('t.pdf'), 1, turn))
            self.addCleanup(d.close)
            for a, b in zip(d.affine(0), d.matrix(0)):
                self.assertAlmostEqual(a, b, 2)


if __name__ == '__main__':
    unittest.main()
