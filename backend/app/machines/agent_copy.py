"""Plan additive changes from saved forwarding policies or the server's setup config."""

import hashlib
import json
import re

from ..config import DevHost
from ..development.targets import Target, TargetError
from ..errors import ApiError, conflict
from . import bootstrap, envfwd, registry


def opencode_config(notes: list[str]):
    # Only conventional config files. Never follow a link or an arbitrary OPENCODE_CONFIG path.
    files = [p for p in bootstrap.opencode_config_files(include_override=False)
             if not p.is_symlink() and not p.parent.is_symlink()]
    partial: set[str] = set()
    omitted = []
    cfg, _ = bootstrap.sanitized_opencode_config(files, partial=partial, omitted=omitted)
    # Provider extensions can store credentials under arbitrary names. Only carry region and
    # literal environment references, not free-form strings, headers, URLs or plugin options.
    providers = cfg.pop('provider', None)
    if isinstance(providers, dict):
        for name, provider in providers.items():
            opts = provider.get('options') if isinstance(provider, dict) else None
            if not isinstance(opts, dict):
                partial.add(name)
                continue
            safe = {k: v for k, v in opts.items() if isinstance(v, str) and (
                re.fullmatch(r'\{env:[A-Za-z_][A-Za-z0-9_]*\}', v) or
                (k == 'region' and re.fullmatch(r'[a-z0-9-]{1,40}', v)))}
            if safe != opts:
                partial.add(name)
            if safe:
                cfg.setdefault('provider', {})[name] = {'options': safe}
    if cfg.get('$schema') != 'https://opencode.ai/config.json':
        cfg.pop('$schema', None)
    for key in ('model', 'small_model', 'enabled_providers', 'disabled_providers'):
        if key not in cfg:
            continue
        values = cfg.get(key) if key.endswith('providers') else [cfg.get(key)]
        # Drop a dependent list as a whole: an empty or narrower allowlist changes semantics.
        if not isinstance(values, list) or not all(isinstance(v, str) and re.fullmatch(r'[\w./:@+-]+', v)
                                                   and v.partition('/')[0] not in partial for v in values):
            omitted.append(key)
            del cfg[key]
    if partial:
        notes.append('Partial OpenCode settings: custom provider adapters, model definitions and unsupported options '
                     'are omitted. Configure these on the target before using those models.')
    if omitted:
        notes.append('Skipped unsupported or dependent selectors: ' + ', '.join(omitted))
    return cfg if cfg.keys() - {'$schema'} else {}


def plan(target: DevHost, source: DevHost | None, script: bool, provider: str):
    notes = []
    cfg = opencode_config(notes) if source is None and provider == 'opencode' else {}
    refs = sorted(set(re.findall(r'\{env:([A-Za-z_][A-Za-z0-9_]*)\}', json.dumps(cfg))))
    choices = {}
    changes = {}
    if provider != 'opencode':
        notes.append(f'{provider}: forwarding only. Copying provider config files is unsupported.')
    elif source is None:
        if cfg:
            choices['config'] = (f"Create {target.work_dir}/opencode/opencode.json (0600) if absent: "
                                 + ', '.join(sorted(cfg)) + '. Environment references: ' + (', '.join(refs) or 'none'))
        else:
            notes.append('No supported OpenCode settings found on this server.')
    if refs:
        missing = [n for n in refs if not target.forward_env or n not in target.env_vars]
        if missing:
            notes.append('Not explicitly forwarded: ' + ', '.join(missing) + '. Script-only forwarding does not '
                         'include names set only in the server process. Review named forwarding or set them on the target.')
        notes.append('Reference values and availability are not checked.')
    if target.source != 'ui':
        notes.append('Forwarding is managed in the server config file.')
    else:
        requested = source.env_vars if source else refs
        # Do not turn an excluded name list into the special empty list meaning "all".
        other_prefixes = tuple(p.upper() + '_' for p in ('opencode', 'codex', 'antigravity') if p != provider)
        names = [n for n in requested if not envfwd.LOCAL_ONLY.match(n)
                 and not n.startswith((*other_prefixes, 'OPENCODE_CONFIG', 'OPENCODE_CLI_CONFIG'))
                 and n not in ('CODEX_HOME', 'ANTIGRAVITY_HOME')]
        enabled = source.forward_env if source else bool(names)
        if names != requested:
            notes.append('Excluded server-local, config override or other agent names: '
                         + ', '.join(n for n in requested if n not in names))
        if enabled and names:
            if target.forward_env and not target.env_vars:
                notes.append('Kept script-only forwarding; a name list would restrict it. Check the script supplies '
                             'these names, since process-only variables are not included: ' + ', '.join(names))
            elif not target.forward_env and target.env_vars:
                notes.append('Kept the inactive target name list. Review it in Edit first.')
            else:
                merged = list(dict.fromkeys([*target.env_vars, *names]))
                if merged != target.env_vars:
                    choices['names'] = 'Forward only these server variables (merged): ' + ', '.join(merged)
                    changes['names'] = dict(forward_env=True, env_vars=merged)
        all_script = source.forward_env and not source.env_vars if source else script
        if all_script:
            if target.env_vars:
                notes.append('Kept the target name list instead of enabling all script variables.')
            elif not target.forward_env:
                choices['script'] = 'Forward eligible agent script variables including future additions (no process-only variables)'
                changes['script'] = dict(forward_env=True)
        if not target.forward_proxy and (not source or source.forward_proxy):
            choices['proxy'] = "Forward this server's proxy settings"
            changes['proxy'] = dict(forward_proxy=True)
        if source and source.ca_bundle and source.ca_bundle != target.ca_bundle:
            if target.ca_bundle:
                notes.append('Kept the target’s existing CA bundle.')
            else:
                choices['ca'] = 'Use server CA bundle: ' + source.ca_bundle
                changes['ca'] = dict(ca_bundle=source.ca_bundle)
        for action, change in list(changes.items()):
            try:
                registry.validate_env({**registry.host_env(target), **change})
            except ApiError as exc:
                notes.append(f'Skipped {action}: {exc.message}')
                del choices[action], changes[action]
    # Bind confirmation to the exact source, destination, forwarding state and sanitized content.
    revision = hashlib.sha256(repr((provider, target, source, choices, notes, cfg)).encode()).hexdigest()
    return dict(choices=choices, notes=notes, revision=revision), changes, cfg


async def create_config(t: Target, target: DevHost, cfg: dict):
    # Publish a completed file with a no-clobber hard link, including against dangling symlinks.
    script = '''set -eu
    umask 077
    dir=$1/opencode
    [ ! -L "$dir" ] || exit 2
    mkdir -p "$dir"
    tmp=$(mktemp "$dir/.copy.XXXXXXXX")
    trap 'rm -f "$tmp"' EXIT
    cat > "$tmp"
    if ! ln -T "$tmp" "$dir/opencode.json"; then
        if [ -e "$dir/opencode.json" ] || [ -L "$dir/opencode.json" ]; then exit 3; fi
        exit 2
    fi
    '''
    try:
        work = await t.expand(target.work_dir)
        rc, _, _ = await t.run(['sh', '-c', script, '_', work], stdin=(json.dumps(cfg, indent=2) + '\n').encode())
        if rc == 3:
            raise conflict('CONFIG_EXISTS', 'opencode.json already exists. Nothing was overwritten.')
        if rc:
            raise TargetError('create failed')
    except TargetError:
        raise ApiError(502, 'CONFIG_COPY_FAILED', 'Check the SSH connection and work folder permissions.') from None
