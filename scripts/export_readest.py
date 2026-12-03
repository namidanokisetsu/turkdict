"""Build compact bilingual and Turkish-only StarDict bundles for Readest."""

import argparse
from array import array
from contextlib import ExitStack
from functools import lru_cache
import gzip
from heapq import merge
import html
from itertools import groupby
import mmap
from pathlib import Path
import re
import shutil
import struct
import sys
from tempfile import TemporaryFile
from unicodedata import normalize

from export_koreader import archive, dictzip

HEADING = re.compile(r'^<div><b>([^<>]+)</b></div>')
FREQUENCY = re.compile(r'^<div class="frequency">Frequency:\s*(\d+)</div>')
TURENG_MORE = re.compile(r'<a href="bword://[^"<>]* \(Tureng\)">More</a>')
TURKISH_LOWER = str.maketrans({'I': 'ı', 'İ': 'i'})
STYLES = '''<style>
h1:has(+div>.turkdict-entry){display:none}
div:has(>.turkdict-entry){margin-top:0}
.turkdict-entry{font-size:calc(1.05rem * var(--dict-font-scale,1));line-height:1.28}
.turkdict-entry :is(div,p,ol,ul,li){margin:0}
.turkdict-entry div:empty{display:none}
.turkdict-entry .turkdict-headword{margin-bottom:.28em;font-weight:600}
.turkdict-entry .turkdict-rank{font-size:.85em;font-weight:400}
.turkdict-entry section+section{margin-top:.4em;padding-top:.3em;border-top:1px solid currentColor}
.turkdict-entry header{font-size:.86em;font-weight:650;margin-bottom:.12em}
.turkdict-entry article+article{margin-top:.27em}
.turkdict-entry details{margin-top:.5em}
.turkdict-entry summary{cursor:pointer;min-height:1.75em}
.turkdict-entry summary[data-turkdict-lookup]{font-weight:600}
</style>'''.replace('\n', '')


def open_pack(stack, ifo):
    metadata = dict(line.split('=', 1) for line in ifo.read_text(encoding='utf-8').splitlines() if '=' in line)
    idx = stack.enter_context(ifo.with_suffix('.idx').open('rb'))
    index = stack.enter_context(mmap.mmap(idx.fileno(), 0, access=mmap.ACCESS_READ))
    if metadata.get('sametypesequence') != 'h' or int(metadata['idxfilesize']) != len(index):
        raise ValueError(f'Unexpected StarDict input: {ifo}')
    raw = stack.enter_context(TemporaryFile())
    with gzip.open(ifo.with_suffix('.dict.dz'), 'rb') as compressed:
        shutil.copyfileobj(compressed, raw, 1024 * 1024)
    raw.flush()
    body = stack.enter_context(mmap.mmap(raw.fileno(), 0, access=mmap.ACCESS_READ))
    return index, body, int(metadata['wordcount'])


def index_records(source, index, expected_count):
    pos = count = 0
    while pos < len(index):
        end = index.find(b'\0', pos)
        word = index[pos:end]
        if not word or end + 9 > len(index):
            raise ValueError(f'Invalid index record in {source} at {pos}')
        offset, size = struct.unpack_from('>II', index, end + 1)
        yield (word.lower(), word), source, offset, size
        pos = end + 9
        count += 1
    if count != expected_count:
        raise ValueError(f'Wrong index record count in {source}: {count}')


def read_article(source, body, offset, size):
    if size == 0 or offset + size > len(body):
        raise ValueError('Index points outside the dictionary data')
    content = body[offset:offset + size].decode('utf-8')
    heading = HEADING.match(content)
    if heading is None:
        raise ValueError('Input entry has no headword block')
    lemma = html.unescape(heading[1])
    content = content[heading.end():]
    frequency = FREQUENCY.match(content)
    if frequency:
        content = content[frequency.end():]
    if source == 'Tureng':
        content = TURENG_MORE.sub('', content)
    return lemma, frequency[1] if frequency else None, content.replace(heading[0], '')


def lookup_key(word):
    return normalize('NFC', word).translate(TURKISH_LOWER).lower()


def group_articles(articles):
    groups = {}
    for source, lemma, frequency, definition in articles:
        key = lookup_key(lemma)
        if key not in groups:
            groups[key] = (lemma, frequency, {})
        name, rank, sources = groups[key]
        groups[key] = (name, rank or frequency, sources)
        sources.setdefault(source, {}).setdefault(definition.strip(), None)
    return groups


def render_group(group, *, alternate=False):
    lemma, rank, sources = group
    name = html.escape(lemma)
    heading = name + (f' <span class="turkdict-rank">#{rank}</span>' if rank else '')
    definitions = []
    for source, senses in sources.items():
        articles = ''.join(f'<article>{sense}</article>' for sense in senses)
        definitions.append(f'<section><header>{source}</header>{articles}</section>')
    contents = ''.join(definitions)
    if alternate:
        return (f'<details><summary data-turkdict-lookup="{name}">{heading}</summary>'
                f'{contents}</details>')
    return f'<div class="turkdict-headword">{heading}</div>{contents}'


def render_entry(groups, exact=None):
    primary = exact or next(iter(groups))
    body = render_group(groups[primary])
    if len(groups) > 1:
        other = ''.join(render_group(group, alternate=True)
                        for key, group in groups.items() if key != primary)
        body += f'<details class="turkdict-other"><summary>Other matches</summary>{other}</details>'
    return (STYLES + f'<div class="turkdict-entry">{body}</div>').encode('utf-8')


def write_index(packs, directory, title, language):
    @lru_cache(maxsize=16384)
    def article(source, offset, size):
        name, (_, body, _) = packs[source]
        return (name, *read_article(name, body, offset, size))

    index_path = directory / 'Turkdict.idx'
    data_path = directory / 'Turkdict.dict'
    iterators = [index_records(source, index, count)
                 for source, (_, (index, _, count)) in enumerate(packs)]
    records = merge(*iterators, key=lambda record: record[0])
    combinations = {}
    offsets = array('I')
    if offsets.itemsize != 4:
        raise RuntimeError('Unexpected sidecar integer size')
    position = data_position = count = 0
    with index_path.open('wb') as index, data_path.open('wb') as data:
        for (_, word), group in groupby(records, key=lambda record: record[0]):
            keys = tuple(dict.fromkeys((source, offset, size) for _, source, offset, size in group))
            if word.endswith(b' (Tureng)') and all(packs[source][0] == 'Tureng' for source, _, _ in keys):
                continue
            groups = None
            cached = combinations.get(keys)
            if cached is None:
                groups = group_articles(article(*key) for key in keys)
                cached = (frozenset(tuple(groups)[1:]), {})
                combinations[keys] = cached
            alternates, layouts = cached
            candidate = lookup_key(word.decode('utf-8')) if alternates else None
            exact = candidate if candidate in alternates else None
            lookup = layouts.get(exact)
            if lookup is None:
                if groups is None:
                    groups = group_articles(article(*key) for key in keys)
                rendered = render_entry(groups, exact)
                lookup = layouts[exact] = (data_position, len(rendered))
                data.write(rendered)
                data_position += len(rendered)
            offsets.append(position)
            index.write(word + b'\0' + struct.pack('>II', *lookup))
            position += len(word) + 9
            count += 1
            if count % 1_000_000 == 0:
                print(f'{count:,} lookup spellings, {len(combinations):,} distinct results', flush=True)
    if sys.byteorder != 'little':
        offsets.byteswap()
    with (directory / 'Turkdict.idx.offsets').open('wb') as sidecar:
        sidecar.write(b'SDOF' + struct.pack('<I', 1))
        offsets.tofile(sidecar)
    (directory / 'Turkdict.ifo').write_text(
        "StarDict's dict ifo file\nversion=2.4.2\n"
        f'bookname={title}\nwordcount={count}\nidxfilesize={position}\nsametypesequence=h\n'
        f'lang={language}\ndescription=Turkish inflections, frequency, and a compact Readest layout.\n',
        encoding='utf-8', newline='\n',
    )
    print(f'{count:,} lookup spellings, {len(combinations):,} distinct results, {data_position:,} data bytes', flush=True)
    return data_path


def export(destination, language, title, sources):
    basename = f'turkdict-{language}-readest-stardict'
    directory = destination / basename
    directory.mkdir()
    with ExitStack() as stack:
        packs = [(name, open_pack(stack, path)) for name, path in sources]
        data = write_index(packs, directory, title, language)
    dictzip(data, data.with_suffix('.dict.dz'))
    data.unlink()
    archive(directory, directory.with_suffix('.zip'))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for source in ('Tureng', 'Wiktionary', 'TDK'):
        parser.add_argument('--' + source.lower(), type=Path, required=True, help=f'{source} .ifo file')
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    args.output.mkdir(parents=True)
    export(args.output, 'tr-en', 'Turkdict Turkish–English',
           (('Tureng', args.tureng), ('Wiktionary', args.wiktionary)))
    export(args.output, 'tr-tr', 'Turkdict Turkish', (('TDK', args.tdk),))


if __name__ == '__main__':
    main()
