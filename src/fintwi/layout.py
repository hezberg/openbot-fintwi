"""Offline input formats and root-relative storage layouts."""
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Provider:
    source_key: str
    status_key: str
    success: str
    cache: tuple[str, ...]
    members: tuple[tuple[str, str], ...] = ()


PROVIDERS = {
    'mineru': Provider('sha256', 'service_state', 'done', ('zip',),
                       (('content', '_content_list.json'), ('full', 'full.md'))),
    'llamaparse': Provider('sample_sha256', 'final_job_status', 'COMPLETED',
                          ('items', 'markdown')),
}


def relative(value):
    if (not isinstance(value, str) or not value.strip() or '\x00' in value
            or '\\' in value or ':' in value):
        raise ValueError('invalid_path')
    path = Path(value)
    if not path.parts or path.is_absolute() or '..' in path.parts:
        raise ValueError('invalid_path')
    return path


def validate_pattern(value, indexed):
    if indexed and isinstance(value, str):
        value = value.replace('{index:02}', '{index}').replace('{index}', '0', 1)
    relative(value)
    if '{' in value or '}' in value:
        raise ValueError('invalid_pattern')


class Layout:
    def __init__(self, config):
        if not isinstance(config, dict) or config.keys() - {'originals', 'providers'}:
            raise ValueError('invalid_layout')
        self.originals = relative(config.get('originals', 'originals'))
        settings = config.get('providers', {})
        if not isinstance(settings, dict) or settings.keys() - PROVIDERS.keys():
            raise ValueError('unknown_provider')
        self.paths = {}
        for name, provider in PROVIDERS.items():
            defaults = dict(root=name, samples='samples.json', receipts='receipts.json')
            for key in provider.cache:
                ext = 'zip' if key == 'zip' else 'json'
                folder = 'zips' if key == 'zip' else key
                defaults[key] = f'results/{folder}/{{index:02}}.{ext}'
            for key, suffix in provider.members:
                defaults[key] = 'results/content_list/{index:02}_' + suffix.lstrip('_')
            overrides = settings.get(name, {})
            if not isinstance(overrides, dict) or overrides.keys() - defaults.keys():
                raise ValueError('unknown_setting')
            paths = defaults | overrides
            for key, value in paths.items():
                validate_pattern(value, key not in ('root', 'samples', 'receipts'))
            self.paths[name] = paths

    def file(self, provider, key, index):
        paths = self.paths[provider]
        filename = paths[key].replace('{index:02}', f'{index:02}').replace('{index}', str(index))
        return relative(paths['root']) / relative(filename)
