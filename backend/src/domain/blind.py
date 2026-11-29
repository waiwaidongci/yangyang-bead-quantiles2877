"""Blind-batch predictions, paired evaluation and takeover rules.

The rules implemented here are deliberately strict:

* Both the incumbent and the candidate freeze a per-bag conversion before any
  measured value lands (``predict``).
* A batch only counts as an independent test for a version that has never had
  that batch's measurements folded into its fit (``used``).
* A candidate may only take over when it converted every bag and its whole
  batch mean absolute error is strictly smaller than the incumbent's. An
  incumbent with a missing conversion loses regardless of its error.
"""

from hashlib import sha256
import json
from statistics import fmean

from .decisions import decide, grade
from .fitting import QuantileMap
from .spec import MAX_DIAMETER_UM, validate_options

SEALED = 'sealed'
TRANSFER = 'transfer'
ROLES = (SEALED, TRANSFER)
BENCHES = ('test', 'reference')
GROUND_TRUTH_BENCH = 'reference'


def _text(value, field):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f'{field} 不能为空')
    text = value.strip()
    if len(text) > 80 or not text.isprintable():
        raise ValueError(f'{field} 须为 1 至 80 个可打印字符')
    return text


def _diameter(value, field):
    if type(value) not in (int, float) or not 0 < value <= MAX_DIAMETER_UM:
        raise ValueError(f'{field} 必须为 0 至 {MAX_DIAMETER_UM:g} μm 范围内的数值')
    return float(value)


def parse_bags(raw_bags) -> list[dict]:
    """Validate a caller-supplied bag list into a canonical, ordered form."""
    if not isinstance(raw_bags, list) or not raw_bags:
        raise ValueError('盲样批至少需要一袋')
    if len(raw_bags) > 5000:
        raise ValueError('单个盲样批最多 5000 袋')
    bags = []
    seen = set()
    for index, item in enumerate(raw_bags, start=1):
        if not isinstance(item, dict):
            raise ValueError(f'第 {index} 袋必须为对象')
        sample = _text(item.get('sample_id'), f'第 {index} 袋 sample_id')
        if sample in seen:
            raise ValueError(f'袋 {sample} 重复')
        seen.add(sample)
        role = item.get('role')
        if role not in ROLES:
            raise ValueError(f'袋 {sample} 的 role 须为 sealed 或 transfer')
        bags.append({'sample_id': sample, 'role': role,
                     'd50_um': _diameter(item.get('d50_um'), f'袋 {sample} 的 d50_um')})
    bags.sort(key=lambda bag: bag['sample_id'])
    return bags


def parse_measurements(raw_measurements) -> list[dict]:
    """Validate a measurement / correction payload."""
    if not isinstance(raw_measurements, list) or not raw_measurements:
        raise ValueError('至少需要一条实测或更正记录')
    if len(raw_measurements) > 5000:
        raise ValueError('单次最多 5000 条实测记录')
    rows = []
    seen = set()
    for index, item in enumerate(raw_measurements, start=1):
        if not isinstance(item, dict):
            raise ValueError(f'第 {index} 条实测记录必须为对象')
        sample = _text(item.get('sample_id'), f'第 {index} 条 sample_id')
        bench = item.get('bench', GROUND_TRUTH_BENCH)
        if bench not in BENCHES:
            raise ValueError(f'测量 {sample} 的 bench 须为 test 或 reference')
        key = (sample, bench)
        if key in seen:
            raise ValueError(f'测量 {sample}/{bench} 重复')
        seen.add(key)
        rows.append({'sample_id': sample, 'bench': bench,
                     'd50_um': _diameter(item.get('d50_um'), f'测量 {sample} 的 d50_um')})
    rows.sort(key=lambda row: (row['sample_id'], row['bench']))
    return rows


def _bag_prediction(converted, settings, bag):
    verdict = decide(converted, settings['fine_cut_um'], settings['coarse_cut_um'],
                     settings['tail_fraction'], settings['ambiguity_um'])
    return {
        'sample_id': bag['sample_id'],
        'role': bag['role'],
        'test_d50_um': bag['d50_um'],
        'empirical_percentile': converted.percentile,
        'aligned_d50_um': converted.reference_um,
        'status': verdict.status,
        'raw_grade': None if converted.percentile is None else _raw_grade(bag['d50_um'], settings),
        'provisional_grade': verdict.provisional_grade,
        'recommended_grade': verdict.recommended_grade,
        'reason': verdict.reason,
        'next_action': verdict.next_action,
    }


def _raw_grade(diameter, settings):
    return grade(diameter, settings['fine_cut_um'], settings['coarse_cut_um'])


def predict(snapshot: dict, settings: dict, bags: list[dict]) -> list[dict]:
    """Freeze one version's per-bag conversion for a sealed batch."""
    config = validate_options(settings)
    mapping = QuantileMap.restore(snapshot)
    return [_bag_prediction(mapping.convert(bag['d50_um']), config, bag) for bag in bags]


def fingerprint(snapshot: dict, settings: dict) -> str:
    encoded = json.dumps({'calibration': snapshot, 'settings': settings},
                         ensure_ascii=False, sort_keys=True, allow_nan=False).encode()
    return sha256(encoded).hexdigest()


def _settled(measurements: dict, sample_id: str) -> float | None:
    entry = measurements.get(sample_id) or {}
    value = entry.get(GROUND_TRUTH_BENCH)
    return None if value is None else float(value)


def summarize(rows: list[dict], measurements: dict, used: bool) -> dict:
    """Per-version coverage and error over the sealed bags of one batch."""
    sealed = [row for row in rows if row['role'] == SEALED]
    references = {row['sample_id']: _settled(measurements, row['sample_id']) for row in sealed}
    measured = sum(value is not None for value in references.values())
    scored = [row for row in sealed
              if row['aligned_d50_um'] is not None and references[row['sample_id']] is not None]
    errors = [row['aligned_d50_um'] - references[row['sample_id']] for row in scored]
    return {
        'bags': len(rows),
        'sealed_bags': len(sealed),
        'predicted': sum(row['aligned_d50_um'] is not None for row in rows),
        'measured_bags': measured,
        'scored_bags': len(scored),
        'mae_um': fmean(map(abs, errors)) if errors else None,
        'bias_um': fmean(errors) if errors else None,
        'used_batch': used,
    }


def _misses(own: list[dict], other: list[dict]) -> list[str]:
    """Bags this version failed to convert although its opponent converted them.

    A bag neither version can convert (outside both calibrations) is a shared
    routing limitation, not a miss.
    """
    aligned = {row['sample_id']: row['aligned_d50_um'] for row in other}
    return sorted(row['sample_id'] for row in own
                  if row['aligned_d50_um'] is None and aligned.get(row['sample_id']) is not None)


def evaluate(batch_id: int, bags: list[dict], predictions: dict, measurements: dict) -> dict:
    """Compare the two frozen versions on one batch. Pure, deterministic, and
    driven only from stored predictions and latest measurements.

    ``valid`` only reflects whether the batch can serve as an independent
    comparison: measurements settled, and neither map fitted on this batch.
    Coverage / error determine the outcome, not the validity.
    """
    sealed_ids = [bag['sample_id'] for bag in bags if bag['role'] == SEALED]
    measured = {sample: _settled(measurements, sample) for sample in sealed_ids}
    complete = bool(sealed_ids) and all(value is not None for value in measured.values())
    incumbent_rows = predictions['incumbent']['rows']
    candidate_rows = predictions['candidate']['rows']
    incumbent = summarize(incumbent_rows, measurements,
                          batch_id in predictions['incumbent'].get('fit_batch_ids', []))
    candidate = summarize(candidate_rows, measurements,
                          batch_id in predictions['candidate'].get('fit_batch_ids', []))
    # A "miss" is a bag one map could not convert while its opponent could.
    # A bag neither map can convert is a shared routing gap, not a miss.
    candidate_missing = _misses(candidate_rows, incumbent_rows)
    incumbent_missing = _misses(incumbent_rows, candidate_rows)
    candidate.update({'missing_samples': candidate_missing, 'covered': not candidate_missing})
    incumbent.update({'missing_samples': incumbent_missing, 'covered': not incumbent_missing})

    blockers = []
    if not sealed_ids:
        blockers.append('批次没有盲样袋，无法评比')
    if not complete:
        pending = [sample for sample, value in measured.items() if value is None]
        blockers.append('盲样实测未全部入账：' + '、'.join(pending))
    if incumbent['used_batch'] or candidate['used_batch']:
        blockers.append('至少一套换算已使用过本批实测，不能作为独立评比')
    valid = not blockers

    winner = None
    reason = None
    if valid:
        if not candidate['covered']:
            winner = 'incumbent'
            reason = '候选版漏算 ' + '、'.join(candidate_missing) + '，不能接手'
        elif not incumbent['covered']:
            winner = 'candidate'
            reason = '在用版漏算 ' + '、'.join(incumbent_missing) + '，按输'
        elif candidate['mae_um'] is not None and incumbent['mae_um'] is not None \
                and candidate['mae_um'] < incumbent['mae_um']:
            winner = 'candidate'
            reason = '候选版换算齐全，整批平均绝对误差更小'
        else:
            winner = 'incumbent'
            reason = '候选版整批平均绝对误差未更小'
    return {
        'batch_id': batch_id,
        'complete': complete,
        'measurements_settled': complete,
        'valid': valid,
        'reasons': blockers,
        'outcome_reason': reason,
        'incumbent': incumbent,
        'candidate': candidate,
        'winner': winner,
        'mae_delta_um': (candidate['mae_um'] - incumbent['mae_um'])
        if candidate['mae_um'] is not None and incumbent['mae_um'] is not None else None,
    }


def slip(batch_id: int, version_id: int, rows: list[dict], issued_at: str) -> dict:
    """The immutable grading slip issued to the warehouse for a sealed batch."""
    return {
        'batch_id': batch_id,
        'version_id': version_id,
        'issued_at': issued_at,
        'rows': [
            {
                'sample_id': row['sample_id'],
                'test_d50_um': row['test_d50_um'],
                'aligned_d50_um': row['aligned_d50_um'],
                'status': row['status'],
                'recommended_grade': row['recommended_grade'],
                'next_action': row['next_action'],
            }
            for row in rows if row['role'] == TRANSFER
        ],
    }
