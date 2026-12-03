from pathlib import Path
import struct
import sys
from tempfile import TemporaryDirectory
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from export_readest import group_articles, read_article, render_entry, write_index


class ReadestExportTests(unittest.TestCase):
    def test_exact_headword_precedes_other_matches_and_sources_share_heading(self):
        groups = group_articles([
            ('Tureng', 'hat', '4321', '<p>line</p>'),
            ('Tureng', 'hatta', '324', '<p>even</p>'),
            ('Tureng', 'hatta', '324', '<p>even</p>'),
            ('Wiktionary', 'hatta', '324', '<p>moreover</p>'),
        ])
        output = render_entry(groups, 'hatta').decode()
        first, other = output.split('<summary>Other matches</summary>')
        self.assertIn('turkdict-headword">hatta ', first)
        self.assertEqual(first.count('#324'), 1)
        self.assertEqual(first.count('<p>even</p>'), 1)
        self.assertIn('<header>Wiktionary</header>', first)
        self.assertIn('data-turkdict-lookup="hat"', other)

    def test_tureng_drops_continuation_link(self):
        body = (b'<div><b>hatta</b></div><div class="frequency">Frequency: 324</div>'
                b'<p>even</p><div><a href="bword://hatta (Tureng)">More</a></div>')
        lemma, rank, definition = read_article('Tureng', body, 0, len(body))
        self.assertEqual((lemma, rank), ('hatta', '324'))
        self.assertIn('<p>even</p>', definition)
        self.assertNotIn('bword:', definition)

    def test_shared_source_offsets_preserve_each_lookup_words_exact_heading(self):
        articles = [b'<div><b>hat</b></div><p>line</p>',
                    b'<div><b>hatta</b></div><p>even</p>']
        index = bytearray()
        for word in (b'hat', b'hatta'):
            offset = 0
            for article in articles:
                index.extend(word + b'\0' + struct.pack('>II', offset, len(article)))
                offset += len(article)
        packs = [('Tureng', (bytes(index), b''.join(articles), 4))]
        with TemporaryDirectory() as temporary:
            body = write_index(packs, Path(temporary), 'Fixture', 'tr-en').read_bytes()
        self.assertIn(b'turkdict-headword">hat<', body)
        self.assertIn(b'turkdict-headword">hatta<', body)
