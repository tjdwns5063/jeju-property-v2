"""Build the self-contained D05 human exception review page."""
import argparse
import hashlib
import json
from html.parser import HTMLParser
from pathlib import Path


class ListingText(HTMLParser):
    """Extract readable frozen text without executing or loading listing markup."""
    hidden_tags = {'script', 'style', 'noscript', 'template', 'svg', 'iframe'}
    line_tags = {'br', 'tr', 'p', 'div', 'li', 'section', 'h1', 'h2', 'h3', 'dt', 'dd'}

    def __init__(self):
        super().__init__()
        self.parts = []
        self.hidden = []

    def handle_starttag(self, tag, attrs):
        if tag in self.hidden_tags:
            self.hidden.append(tag)
        elif not self.hidden and tag in self.line_tags:
            self.parts.append('\n')

    def handle_endtag(self, tag):
        if self.hidden and self.hidden[-1] == tag:
            self.hidden.pop()
        elif not self.hidden and tag in self.line_tags:
            self.parts.append('\n')

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(data + ' ')

    def extract(self, markup):
        self.feed(markup)
        self.close()
        lines = (' '.join(line.split()) for line in ''.join(self.parts).splitlines())
        return '\n'.join(line for line in lines if line)


def build(folder):
    packet = (folder / 'blind/packet.json').read_bytes()
    catalog = (folder / 'blind/catalog.json').read_bytes()
    rows = json.loads(packet)
    for row in rows:
        for source in ('list', 'detail'):
            row[source + '_text'] = ListingText().extract(row.get(source + '_html') or '')
        if row.get('additional_detail'):
            extra = row['additional_detail']
            extra['text'] = ListingText().extract(extra['html'])
    data = {'dataset_id': hashlib.sha256(packet + b'\0' + catalog).hexdigest(),
            'packet': rows, 'catalog': json.loads(catalog)}
    sample_ids = {row['case_id'] for row in rows}
    if len(sample_ids) != len(rows):
        raise ValueError('중복 case_id')
    for name in ('ai_results', 'evaluator_only', 'comparison', 'human_queue'):
        raw = (folder / (name + '.json')).read_bytes()
        if name == 'human_queue':
            data['queue_sha256'] = hashlib.sha256(raw).hexdigest()
        records = json.loads(raw)
        ids = {record['sample_id'] for record in records}
        if len(ids) != len(records) or not ids <= sample_ids:
            raise ValueError(f'{name}의 sample_id를 확인하세요')
        data[name] = records
    template = Path(__file__).with_suffix('.html').read_text(encoding='utf-8')
    content = json.dumps(data, ensure_ascii=False, separators=(',', ':'), allow_nan=False)
    # Escape every markup opener, including closing script tags inside listing excerpts.
    html = template.replace('__D05_PAYLOAD__', content.replace('<', r'\u003c'))
    target = folder / 'review.html'
    target.write_text(html, encoding='utf-8')
    return target


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder', nargs='?', type=Path, default=Path('artifacts/d05-ai'))
    print(build(parser.parse_args().folder))
