"""Private checked rules for automatic transfer and engineering callbacks.

Saved rules are private application data, never inferred from nearby documents.
They can be rebound only to the same report content and semantic Form 3 inputs.
"""
from collections import Counter
from dataclasses import asdict, dataclass, fields, replace
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import sys
from tempfile import NamedTemporaryFile, TemporaryDirectory
from .packet import plan_packet
from .packet_models import ControlColumn, ReportArticle, TransferOptions
from .service import load_package_report
from .workbook import read_form3

@dataclass(frozen=True)
class Question:
    key: str
    title: str
    detail: str
    choices: tuple[tuple[str, str], ...]

class _Cancelled(Exception):
    pass

def _digest(path):
    return sha256(Path(path).read_bytes()).hexdigest()

def _json(data):
    return json.dumps(data, sort_keys=True, ensure_ascii=True, separators=(',', ':'))

def default_store_dir():
    override = os.environ.get('AM_CMM_DECISION_STORE')
    if override:
        return Path(override).expanduser()
    if sys.platform == 'darwin':
        return Path.home() / 'Library/Application Support/AM CMM to FAIR/rules'
    if sys.platform == 'win32':
        return Path(os.environ.get('LOCALAPPDATA', str(Path.home() / 'AppData/Local'))) / 'AM CMM to FAIR/rules'
    return Path(os.environ.get('XDG_DATA_HOME', str(Path.home() / '.local/share'))) / 'am-cmm-fair/rules'

def _form_signature(form, *, canonical_labels=True, canonical_styles=False):
    ignored = {'existing_result', 'results_present', 'existing_tooling', 'tooling_present', 'inspection_cells'}
    if not canonical_styles:
        ignored.add('requirement_format')  # Preserve the original version 1 contract.
    targets = []
    for target in form.targets:
        evidence = {f.name: getattr(target, f.name) for f in fields(target) if f.name not in ignored}
        if canonical_styles and target.requirement_format:
            origin = r'(FAIR_REQUIREMENT_SOURCE: ' + re.escape(form.sheet_name) + r'![A-Z]+[1-9][0-9]*; )'
            evidence['requirement_evidence'] = re.sub(
                origin + r'style -?[0-9]+; (?=font )', r'\1', target.requirement_evidence, count=1)
        raw = target.raw_char_no
        if canonical_labels and re.fullmatch(r'[0-9]+[A-Z]', target.char_no) and re.fullmatch(r'[0-9]*[A-Za-z]', raw):
            # Normalize only the printed characteristic suffix, not requirements,
            # worksheet names, destination anchors or the retained review evidence.
            evidence['raw_char_no'] = raw.upper()
            evidence['characteristic_evidence'] = target.characteristic_evidence.replace(
                f' raw {raw!r}', f' raw {raw.upper()!r}', 1,
            )
        targets.append(evidence)
    payload = {'sheet': form.sheet_name, 'part': form.sheet_path, 'identities': form.identities,
               'units': form.units, 'issues': form.issues, 'targets': targets}
    return sha256(_json(payload).encode()).hexdigest()

def register_local_rule(form_path, report_paths, options, *, label, store_dir=None):
    """Install an explicitly checked rule through local setup, not a desktop picker."""
    if not isinstance(label, str) or not label.strip() or type(options) is not TransferOptions:
        raise ValueError('A labelled checked TransferOptions record is required')
    form = read_form3(Path(form_path), reporting_groups=True)
    hashes = sorted({_digest(path) for path in report_paths})
    if form.sha256 != options.workbook_sha256 or set(hashes) != set(options.report_sha256s):
        raise ValueError('Checked rules must match the exact setup input fingerprints')
    record = dict(version=2, label=label.strip(), form_signature=_form_signature(form, canonical_styles=True), original_workbook_sha256=form.sha256, report_sha256s=hashes, options=asdict(options))
    directory = Path(store_dir) if store_dir is not None else default_store_dir()
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    key = sha256(_json((record['form_signature'], hashes, label, options.selected_article)).encode()).hexdigest()
    path = directory / (key + '.json')
    temporary = None
    try:
        with NamedTemporaryFile(mode='w', encoding='utf-8', prefix=key + '-', suffix='.tmp', dir=directory, delete=False) as handle:
            temporary = Path(handle.name)
            handle.write(_json(record) + '\n')
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    return path

def _saved_rules(form, hashes, directory):
    result = []
    warnings = []
    # Earlier records remain valid against their exact original label spelling.
    signatures = {
        1: {_form_signature(form), _form_signature(form, canonical_labels=False)},
        2: {_form_signature(form, canonical_styles=True)},
    }
    form_mismatch = False

    def unique(pairs):
        if len(dict(pairs)) != len(pairs):
            raise ValueError('duplicate field')
        return dict(pairs)
    for path in sorted(directory.glob('*.json')):
        try:
            if path.is_symlink() or path.stat().st_size > 2000000:
                raise ValueError('unsupported saved rule file')
            data = json.loads(path.read_text(encoding='utf-8'), object_pairs_hook=unique)
            if set(data) != {'version', 'label', 'form_signature', 'original_workbook_sha256', 'report_sha256s', 'options'} or type(data['version']) is not int or data['version'] not in signatures:
                raise ValueError('unsupported saved rule format')
            options = TransferOptions.from_dict(data['options'])
            if not isinstance(data['label'], str) or not data['label'].strip() or (not isinstance(data['original_workbook_sha256'], str)) or (re.fullmatch('[0-9a-f]{64}', data['original_workbook_sha256']) is None) or (data['original_workbook_sha256'] != options.workbook_sha256) or (set(data['report_sha256s']) != set(options.report_sha256s)):
                raise ValueError('inconsistent saved rule scope')
            if set(data['report_sha256s']) == set(hashes):
                if data['form_signature'] in signatures[data['version']]:
                    result.append((path.stem, data['label'], replace(options, workbook_sha256=form.sha256, report_sha256s=tuple(hashes))))
                else:
                    form_mismatch = True
        except (ValueError, TypeError, OSError, KeyError):
            warnings.append('A saved local rule could not be validated and was not used.')
    if form_mismatch and not result:
        warnings.append('SAVED_RULE_FORM_MISMATCH: checked rules match these reports, but the FAIR characteristics, '
                        'fonts, formats, identifiers or destinations differ from their setup evidence. No saved rule was applied.')
    return (result, warnings)

def _choose(ask, key, title, detail, choices):
    question = Question(key, title, detail, tuple(choices))
    answer = ask(question)
    if answer is None:
        raise _Cancelled
    if answer not in dict(question.choices):
        raise ValueError('Invalid in-app answer for ' + key)
    return answer


def _confirm_controls(plan, options, choose):
    pending = [d for d in plan.decisions if 'RESULT_COLUMN_UNRESOLVED' in d.reasons]
    if not pending:
        return options
    action = choose(
        'controls', 'Unresolved geometric control outputs',
        f'{len(pending)} target rows have competing printed control fields. '
        'Choose a source column only when its measurement meaning is established. '
        'You can keep them all for review, or review each row here. Historical FAIR values are not used.',
        [('hold', 'Keep these controls unresolved'), ('review', 'Review source columns in the app')],
    )
    if action == 'hold':
        return options
    columns = list(options.control_columns)
    for decision in pending:
        sources = [s for s in plan.sources if decision.target_key in s.candidate_targets
                   and s.article == plan.article and s.kind == 'machine' and s.actual_column != 'MEAS']
        available = [name for name in ('Actual', 'Deviation', 'Error')
                     if sources and all(getattr(s, name.lower()) for s in sources)]
        if not available:
            continue
        detail = f'Characteristic {decision.target_key}. Selecting a column records a TEST ONLY rule for this input. '
        detail += 'Actual means the upper printed Actual; a lower axis component is separate evidence.\n\n'
        for source in sources:
            detail += (f'{source.source_name}, page {source.page}, CMM line {source.line_no}, '
                       f'{source.element_name}, {source.source_type}: '
                       f'Actual[{source.axis}]={source.actual}; lower Actual[{source.detail_axis}]={source.detail_actual}; '
                       f'Deviation={source.deviation}; Error={source.error}\n')
        selected = choose('control:' + decision.target_key, 'Control output — ' + decision.target_key,
                          detail, [('hold', 'Keep this target unresolved')]
                          + [(name, 'Use printed ' + name + (' (upper row)' if name == 'Actual' else '')) for name in available])
        if selected != 'hold':
            columns = [c for c in columns if c.target_key != decision.target_key]
            columns.append(ControlColumn(decision.target_key, selected))
            options = replace(options, control_columns=tuple(columns), test_only=True)
    return options

def transfer_guided(form_path, report_paths, ask, *, store_dir=None, output_path=None):
    """Ask on the caller's UI boundary, then use the ordinary proof-checked writer.

    ask(Question) returns a listed choice key, or None to cancel. No output is
    published before all questions and input freshness checks complete.
    """
    try:
        return _transfer_guided(form_path, report_paths, ask, store_dir, output_path)
    except _Cancelled:
        return None


def transfer_automatic(form_path, report_paths, *, store_dir=None, output_path=None):
    """Apply uniquely matching checked rules, without requesting new decisions.

    Unresolved facts remain ordinary planner holds. The service always saves a
    review-only draft for supported workbooks whose global checks are blocked.
    """
    from .desktop import transfer_with_options

    form_path = Path(form_path)
    paths = (Path(report_paths),) if isinstance(report_paths, (str, Path)) else tuple(map(Path, report_paths))
    if not paths:
        raise ValueError('Select at least one report')
    form = read_form3(form_path, reporting_groups=True)
    before = {path: _digest(path) for path in (form_path, *paths)}
    if form.sha256 != before[form_path]:
        raise ValueError('The selected workbook changed during preparation; select it again.')
    hashes = tuple(sorted({before[path] for path in paths}))
    directory = Path(store_dir) if store_dir is not None else default_store_dir()
    saved, warnings = _saved_rules(form, hashes, directory)
    # Labels and approval references can differ without changing a decision.
    # Never combine distinct records or choose a convention by file order.
    effective = {_json(asdict(replace(record, reference=''))) for _, _, record in saved}
    options = TransferOptions()
    if len(effective) == 1:
        options = saved[0][2]
        applied = ', '.join(key + ' (' + label + ')' for key, label, _ in saved)
        resolution = 'AUTOMATIC_RULE_APPLIED: ' + applied
    elif effective:
        resolution = ('SAVED_RULES_AMBIGUOUS: competing checked decisions; no saved rule applied. '
                      'Only independently established baseline matches may transfer. Candidates: '
                      + ', '.join(key + ' (' + label + ')' for key, label, _ in saved))
    else:
        resolution = 'AUTOMATIC_BASELINE: no applicable saved rule; unresolved facts remain in CMM Review.'
    options = replace(options, workbook_sha256=form.sha256, report_sha256s=hashes,
                      reference=' | '.join(filter(None, (options.reference, resolution, *warnings))))
    if any(_digest(path) != value for path, value in before.items()):
        raise ValueError('The selected input files changed during automatic preparation. Select them again and restart.')
    return transfer_with_options(form_path, paths, output_path, options=options)


def _transfer_guided(form_path, report_paths, ask, store_dir, output_path):
    from .desktop import transfer_with_options
    form_path = Path(form_path)
    paths = (Path(report_paths),) if isinstance(report_paths, (str, Path)) else tuple(map(Path, report_paths))
    if not paths:
        raise ValueError('Select at least one report')
    form = read_form3(form_path, reporting_groups=True)
    before = {path: _digest(path) for path in (form_path, *paths)}
    if form.sha256 != before[form_path]:
        raise ValueError('The selected workbook changed during preparation; select it again.')
    hashes = sorted({before[path] for path in paths})
    directory = Path(store_dir) if store_dir is not None else default_store_dir()
    saved, warnings = _saved_rules(form, hashes, directory)
    options = TransferOptions()
    answers = []

    def choose(key, title, detail, choices):
        value = _choose(ask, key, title, detail, choices)
        answers.append(key + '=' + value)
        return value
    if saved:
        detail = 'Previously checked rules match these report fingerprints and all Form 3 characteristic requirements and destinations. Choose a rule set to reuse, or continue without it. No physical assignment is inferred from counts.\n\n'
        for key, label, record in saved:
            detail += f'{label}: {len(record.bindings)} feature bindings, {len(record.manual_group_scopes)} manual scopes, {len(record.control_columns)} control rules, {len(record.proposed_bindings)} unapproved proposals, {len(record.raster_evidence)} source transcriptions. ' + ('TEST ONLY — Quality confirmation pending.' if record.draft_test_only else 'Recorded reference: ' + record.reference) + '\n'
        selection = choose('saved_rules', 'Previously checked rules', detail, [(key, label + (' — TEST ONLY' if record.draft_test_only else '')) for key, label, record in saved] + [('none', 'Continue without saved mappings')])
        if selection != 'none':
            options = next((record for key, _, record in saved if key == selection))
    options = replace(options, pairing_confirmed=False, dimensional_units=None, workbook_sha256=form.sha256, report_sha256s=tuple(hashes))
    with TemporaryDirectory(prefix='am-cmm-preflight-') as folder:
        reports = tuple((load_package_report(path, options, evidence_dir=Path(folder)) for path in paths))
    if any((report.sha256 != before[path] for path, report in zip(paths, reports))):
        raise ValueError('A selected report changed during preparation; select it again.')
    assignments = {item.report_sha256: item.article for item in options.report_articles}
    unlabelled = [r for r in reports if not r.identities.get('serial', '').strip() and r.sha256 not in assignments]
    if len(hashes) > 1 and unlabelled:
        known = sorted({assignments.get(r.sha256, r.identities.get('serial', '').strip()) for r in reports} - {''})
        if not known:
            grouping = choose('unlabelled_articles', 'Which articles do these reports describe?', 'These reports have no printed serials. Confirm a common inspected article only if you have established that they are complementary reports for it. Otherwise keep them separate or unresolved. This decision is TEST ONLY.\n' + '\n'.join((r.source for r in unlabelled)), [('same', 'Confirmed: these reports describe one inspected article'), ('separate', 'They describe separate articles'), ('hold', 'Article relationship is unknown')])
            if grouping != 'hold':
                assignments.update({r.sha256: 'Confirmed article' if grouping == 'same' else 'Article ' + str(index) for index, r in enumerate(unlabelled, 1)})
        else:
            for index, report in enumerate(unlabelled, 1):
                choices = {str(i): article for i, article in enumerate(known)}
                selection = choose('article_for_report_' + str(index), 'Identify the unlabelled article', report.source + ' has no printed serial. Choose a verified article association or leave it unresolved. This decision is TEST ONLY.', list(choices.items()) + [('separate', 'A separate article'), ('hold', 'Not established')])
                if selection != 'hold':
                    assignments[report.sha256] = choices.get(selection, 'Unlabelled article ' + str(index))
        options = replace(options, report_articles=tuple((ReportArticle(key, value) for key, value in assignments.items())), test_only=True)
    articles = sorted({assignments.get(r.sha256, r.identities.get('serial', '').strip()) for r in reports} - {''})
    if len(articles) > 1 and options.selected_article not in articles and (form.identities.get('serial', '') not in articles):
        article = choose('article', 'Which inspected article?', 'These reports describe different articles. Choose one for this output; measurements from the other articles will remain separate.\n' + '\n'.join((f"{r.source}: {assignments.get(r.sha256, r.identities.get('serial', 'Not printed'))}" for r in reports)), [(article, article) for article in articles] + [('', 'Leave article selection unresolved')])
        options = replace(options, selected_article=article)
    probe = plan_packet(form, reports, replace(options, pairing_confirmed=True, dimensional_units='mm'))
    if not probe.blocked:
        initial = plan_packet(form, reports, options)
        if any(('IDENTITY_MISSING:' in issue or 'WORKBOOK_METADATA_MISSING:' in issue for issue in initial.issues)):
            confirmed = choose('pairing', 'Confirm the selected job', 'A common drawing/part identifier is not fully printed. Confirm that this FAIR and the selected reports belong to the same inspected job/article. Confirmation records an assumption and labels this draft TEST ONLY.\n' + form_path.name + '\n' + '\n'.join((path.name for path in paths)), [('confirm', 'Confirm this pairing for this TEST ONLY draft'), ('hold', 'Not established — keep all readings for review')])
            options = replace(options, pairing_confirmed=confirmed == 'confirm', test_only=True)
        active = [r for r in reports if assignments.get(r.sha256, r.identities.get('serial', '').strip() or probe.article) == probe.article]
        missing = [label for owner, label in [(form, form_path.name), *((r, r.source) for r in active)] if not owner.units.strip()]
        # Use the canonical package checks also for omissions on individual PDF pages.
        unconfirmed = plan_packet(form, reports, options)
        confirmed = plan_packet(form, reports, replace(options, dimensional_units='mm'))
        unit_omissions = sorted(set(unconfirmed.issues) - set(confirmed.issues))
        if missing or unit_omissions:
            detail = 'Dimensional units are not completely printed. '
            if missing:
                detail += 'Affected files: ' + ', '.join(missing) + '. '
            detail += ('Confirm that these readings and FAIR requirements are millimetres. '
                       'This is recorded as TEST ONLY; printed conflicts cannot be overridden.\n'
                       + '\n'.join(unit_omissions))
            units = choose('units', 'Confirm missing dimensional units', detail,
                           [('mm', 'Confirmed millimetres for this TEST ONLY draft'),
                            ('hold', 'Units unknown — keep readings for review')])
            options = replace(options, dimensional_units='mm' if units == 'mm' else None, test_only=True)
        current = plan_packet(form, reports, options)
        if not current.blocked:
            bound = {b.target_key for b in options.bindings} | {key for scope in options.manual_group_scopes for key in scope.target_keys}
            parents = Counter((re.match('(\\d+)', t.char_no)[1] for t in form.targets if re.fullmatch('\\d+[A-Z]', t.char_no) and t.char_no not in bound))
            counts = Counter((r.dim_no for report in active for r in report.records))
            groups = [parent for parent, count in parents.items() if count > 1 and count == counts[parent]]
            if groups and (not options.reporting_slots):
                slots = choose('instances', 'What do the repeated suffixes mean?', 'Unassigned groups ' + ', '.join(groups) + ' have matching counts. Counts do not prove physical identity. Use report order only if these A/B/C suffixes are documented result slots; fixed physical locations need explicit feature bindings.', [('hold', 'Keep physical assignments unresolved'), ('slots', 'Confirm these are result slots in printed report order — TEST ONLY')])
                if slots == 'slots':
                    options = replace(options, reporting_slots=True, test_only=True)
            current = plan_packet(form, reports, options)
            options = _confirm_controls(current, options, choose)
            current = plan_packet(form, reports, options)
            negative = any((s.raw_token.startswith(('-', '−')) and s.role in {'length', 'diameter', 'depth', 'scalar'} and (s.rule == 'NUMBERED_MACHINE') for decision in current.decisions for s in decision.selections))
            if negative and (not options.scalar_magnitude):
                sign = choose('sign', 'How should signed scalar lengths be reported?', 'Some directly associated scalar measurements are negative. Keep their printed signs, or confirm the positive-magnitude reporting convention. Raw signs and any conversion remain in CMM Review. This does not change coordinates or geometric controls.', [('signed', 'Keep the printed signed readings'), ('magnitude', 'Use positive magnitudes for scalar lengths — TEST ONLY')])
                if sign == 'magnitude':
                    options = replace(options, scalar_magnitude=True, test_only=True)
    stamp = datetime.now(timezone.utc).isoformat(timespec='seconds')
    reference = options.reference
    if answers:
        reference += ' | In-app ' + stamp + ': ' + ', '.join(answers)
    if warnings:
        reference += ' | ' + ' '.join(warnings)
    options = replace(options, reference=reference.strip(' |'))
    plan = plan_packet(form, reports, options)
    if plan.blocked:
        action = choose('blocked', 'The transfer still needs review',
                        'Some checks remain unresolved or conflicting, so no measurements will be written. '
                        'Printed conflicts and malformed data cannot be overridden. '
                        'Save a review-only copy, or cancel and recheck the inputs and decisions.\n\n'
                        + '\n'.join(plan.issues),
                        [('review', 'Save a review-only workbook with zero measurement writes'),
                         ('cancel', 'Cancel without saving')])
        if action == 'cancel':
            return None
    if any((_digest(path) != value for path, value in before.items())):
        raise ValueError('The selected input files changed during confirmation. Select them again and restart.')
    return transfer_with_options(form_path, paths, output_path, options=options)
