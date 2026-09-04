"""Adversarial citation-contract tests; synthetic mutations of the real ruleset."""

from pathlib import Path
import pytest
import yaml
from saglama_engine.engine.errors import RulesetError
from saglama_engine.engine.rulesets import DEFAULT_RULESETS_DIR, parse_ruleset


def raw_rules():
    return yaml.safe_load((DEFAULT_RULESETS_DIR / 'tkbb_current.yaml').read_text())


def test_secondary_quote_cannot_enter_engine():
    raw = raw_rules()
    raw['screens'][0]['quote_reported'] = raw['screens'][0].pop('quote')
    with pytest.raises(RulesetError, match='alıntısız'):
        parse_ruleset(raw, Path('reported.yaml'))


@pytest.mark.parametrize('mutation', ['sources', 'unknown_source', 'empty_text', 'clause',
                                      'page', 'hash', 'file', 'timestamp', 'naive', 'reported'])
def test_primary_citation_must_be_locatable(mutation):
    raw = raw_rules()
    quote = raw['screens'][0]['quote'][0]
    source = raw['sources']['standart']
    if mutation == 'sources':
        raw['sources'] = {}
    elif mutation == 'unknown_source':
        quote['source'] = 'missing'
    elif mutation == 'empty_text':
        quote['text'] = '  '
    elif mutation == 'clause':
        del quote['clause']
    elif mutation == 'page':
        del quote['pdf_page']
    elif mutation == 'hash':
        source['sha256'] = 'not-a-hash'
    elif mutation == 'file':
        del source['file']
    elif mutation == 'timestamp':
        del source['fetched_at']
    elif mutation == 'naive':
        source['fetched_at'] = '2026-07-17'
    elif mutation == 'reported':
        source['evidence_status'] = 'REPORTED'
    with pytest.raises(RulesetError):
        parse_ruleset(raw, Path('mutated.yaml'))


def test_grace_tolerance_also_requires_primary_quote():
    raw = raw_rules()
    del raw['grace_band']['quote']
    with pytest.raises(RulesetError, match='quote'):
        parse_ruleset(raw, Path('grace-without-source.yaml'))
