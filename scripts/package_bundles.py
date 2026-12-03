"""Package the Readest, Yomitan, and rebuild downloads for a Turkdict release."""

import argparse
from pathlib import Path
import shutil
from zipfile import ZIP_STORED, ZipFile, ZipInfo

from export_koreader import archive


def yomitan_bundle(destination, inputs):
    with ZipFile(destination, 'w') as bundle:
        for path in inputs:
            with ZipFile(path) as dictionary:
                if 'index.json' not in dictionary.namelist() or dictionary.testzip() is not None:
                    raise ValueError(f'Invalid Yomitan dictionary: {path}')
            info = ZipInfo(path.name, (1980, 1, 1, 0, 0, 0))
            info.compress_type = ZIP_STORED
            with path.open('rb') as source, bundle.open(info, 'w', force_zip64=True) as target:
                shutil.copyfileobj(source, target)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--readest', required=True, type=Path)
    parser.add_argument('--individual', required=True, type=Path)
    parser.add_argument('--wiktionary', required=True, type=Path,
                        help='Folder containing the Wiktionary StarDict input')
    parser.add_argument('--destination', required=True, type=Path)
    args = parser.parse_args()
    args.destination.mkdir(parents=True)

    for language, dictionary in (('tr-en', 'tureng'), ('tr-tr', 'tdk')):
        name = f'turkdict-{language}-readest-stardict.zip'
        source = args.readest / name
        with ZipFile(source) as bundle:
            folder = name.removesuffix('.zip')
            expected = {f'{folder}/Turkdict{suffix}'
                        for suffix in ('.ifo', '.idx', '.dict.dz', '.idx.offsets')}
            if set(bundle.namelist()) != expected or bundle.testzip() is not None:
                raise ValueError(f'Invalid Readest bundle: {source}')
        shutil.copyfile(source, args.destination / name)
        yomitan_bundle(args.destination / f'turkdict-{language}-yomitan.zip', [
            args.individual / f'turkish-{dictionary}-yomitan.zip',
            args.individual / 'turkish-forms-yomitan.zip',
        ])

    archive(args.wiktionary, args.destination / 'turkish-wiktionary-stardict.zip')


if __name__ == '__main__':
    main()
