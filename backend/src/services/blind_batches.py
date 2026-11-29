import json

from fastapi import HTTPException
from sqlalchemy import select

from src.constants.workflow import BatchStatus, EventAction, VersionStatus
from src.domain import blind
from src.domain.fitting import Histogram, QuantileMap
from src.domain.records import assemble, parse_rows
from src.domain.spec import REFERENCE, TEST
from src.models.batch import BlindBatch
from src.models.ledger import BatchLedger
from src.models.version import MapVersion
from src.services.audit import record, utc_stamp
from src.services.catalog import get_dataset


def version_info(version):
    return {
        'id': version.id,
        'label': version.label,
        'status': version.status,
        'created_at': version.created_at,
        'dataset_id': version.dataset_id,
        'fingerprint': version.fingerprint,
        'defeated_version_id': version.defeated_version_id,
        'fit_batch_ids': list(version.fit_batch_ids or []),
    }


def build_calibration(rows: list[dict], settings: dict) -> tuple[dict, dict]:
    """Fit a frozen map from the baseline rows of a dataset only."""
    study = assemble(parse_rows(rows, require_blind=False), require_blind=False)
    for bench in (TEST, REFERENCE):
        if not study.baseline[bench]:
            raise ValueError(f'{bench} 台缺少基线直方图')
    mapping = QuantileMap(Histogram.fit(study.baseline[TEST]), Histogram.fit(study.baseline[REFERENCE]))
    snapshot = mapping.snapshot()
    return snapshot, mapping


def versions(session, status=None):
    statement = select(MapVersion).order_by(MapVersion.id.desc()).limit(200)
    if status is not None:
        statement = statement.where(MapVersion.status == status)
    return [version_info(version) for version in session.scalars(statement)]


def latest_incumbent(session) -> MapVersion | None:
    return session.scalar(select(MapVersion).where(MapVersion.status == VersionStatus.INCUMBENT)
                          .order_by(MapVersion.id.desc()).limit(1))


def get_version(session, version_id) -> MapVersion:
    version = session.get(MapVersion, version_id)
    if version is None:
        raise LookupError('找不到换算版本')
    return version


def create_version(session, payload, actor):
    dataset = get_dataset(session, payload.dataset_id)
    snapshot, _ = build_calibration(dataset.rows, payload.settings)
    digest = blind.fingerprint(snapshot, payload.settings)
    if session.scalar(select(MapVersion).where(MapVersion.fingerprint == digest)):
        raise HTTPException(409, '相同校准数据与参数已存在同名版本')
    status = payload.status
    if status == VersionStatus.INCUMBENT and latest_incumbent(session) is not None:
        raise HTTPException(409, '已存在在用版本，新版本须以候选身份入册')
    if status not in (VersionStatus.INCUMBENT, VersionStatus.CANDIDATE):
        raise ValueError('新版本只能登记为 incumbent 或 candidate')
    fit_batch_ids = sorted(set(payload.fit_batch_ids))
    for batch_id in fit_batch_ids:
        batch = get_batch(session, batch_id)
        if batch.status == BatchStatus.SEALED:
            raise HTTPException(409, f'盲样批 {batch_id} 的实测尚未入账，不能计入拟合')
    version = MapVersion(label=payload.label, created_by=actor.id, created_at=utc_stamp(),
                         status=status, dataset_id=payload.dataset_id, settings=payload.settings,
                         calibration=snapshot, fingerprint=digest, fit_batch_ids=fit_batch_ids,
                         defeated_version_id=None)
    session.add(version)
    session.flush()
    record(session, EventAction.VERSION_CREATED, version.id, actor.id)
    session.commit()
    return version_info(version)


def _batch_versions(session, payload):
    incumbent = get_version(session, payload.incumbent_version_id)
    candidate = get_version(session, payload.candidate_version_id)
    if incumbent.id == candidate.id:
        raise ValueError('候选版与在用版不能相同')
    # A suspended challenger may be paired with the current incumbent for an
    # independent blind re-verification; the flag is what authorises that.
    candidate_allowed = {VersionStatus.CANDIDATE}
    if payload.reverification:
        candidate_allowed.add(VersionStatus.SUSPENDED)
    if incumbent.status != VersionStatus.INCUMBENT:
        raise HTTPException(409, '评比须以当前在用版为对手')
    if candidate.status not in candidate_allowed:
        raise HTTPException(409, '候选版须处于候选状态，停发版本仅可参加独立盲样复验')
    return incumbent, candidate


def batch_info(batch):
    return {
        'id': batch.id,
        'name': batch.name,
        'status': batch.status,
        'created_at': batch.created_at,
        'incumbent_version_id': batch.incumbent_version_id,
        'candidate_version_id': batch.candidate_version_id,
        'reverification': batch.reverification,
        'bags': batch.bags,
        'predictions': batch.predictions,
        'measurements': batch.measurements,
        'evaluation': batch.evaluation,
        'decision': batch.decision,
    }


def _require_unmeasured(batch, sample_ids):
    recorded = set(batch.measurements)
    clash = sorted(recorded & set(sample_ids))
    if clash:
        raise HTTPException(409, '以下袋的实测已入账，更正请走 corrections：' + '、'.join(clash))


def _dump(items):
    return [item.model_dump() if hasattr(item, 'model_dump') else item for item in items]


def seal_batch(session, payload, actor):
    incumbent, candidate = _batch_versions(session, payload)
    bags = blind.parse_bags(_dump(payload.bags))
    if session.scalar(select(BlindBatch).where(BlindBatch.name == payload.name)):
        raise HTTPException(409, '同名盲样批已存在')
    predictions = {
        'incumbent': {'version_id': incumbent.id, 'rows': blind.predict(incumbent.calibration, payload.settings, bags),
                      'fit_batch_ids': list(incumbent.fit_batch_ids)},
        'candidate': {'version_id': candidate.id, 'rows': blind.predict(candidate.calibration, payload.settings, bags),
                      'fit_batch_ids': list(candidate.fit_batch_ids)},
    }
    batch = BlindBatch(name=payload.name, created_by=actor.id, created_at=utc_stamp(),
                       status=BatchStatus.SEALED, incumbent_version_id=incumbent.id,
                       candidate_version_id=candidate.id, reverification=payload.reverification,
                       settings=payload.settings, bags=bags, predictions=predictions,
                       measurements={}, evaluation=None, decision=None)
    session.add(batch)
    session.flush()
    session.add(BatchLedger(batch_id=batch.id, kind=EventAction.BATCH_SEALED, actor_id=actor.id,
                            created_at=batch.created_at, payload={'bags': bags}))
    record(session, EventAction.BATCH_SEALED, batch.id, actor.id)
    session.commit()
    return batch_info(batch)


def _recompute(session, batch):
    # "Used batch" is resolved against the versions' *current* fit inputs, so a
    # version registered with this batch in its fit is never an independent test,
    # even if it was flagged before sealing.
    predictions = json.loads(json.dumps(batch.predictions))
    for side, version_id in (('incumbent', batch.incumbent_version_id),
                             ('candidate', batch.candidate_version_id)):
        version = session.get(MapVersion, version_id)
        predictions[side]['fit_batch_ids'] = list(version.fit_batch_ids or []) if version else []
    batch.evaluation = blind.evaluate(batch.id, batch.bags, predictions, batch.measurements)


def record_measurements(session, batch_id, payload, actor, *, correction=False):
    batch = session.scalar(select(BlindBatch).where(BlindBatch.id == batch_id).with_for_update())
    if batch is None:
        raise LookupError('找不到盲样批')
    if batch.status in (BatchStatus.DECIDED, BatchStatus.REVOKED) and not correction:
        raise HTTPException(409, '该批已接手或撤销，新实测请以更正记录提交')
    rows = blind.parse_measurements(_dump(payload.measurements))
    sample_ids = {row['sample_id'] for row in rows}
    known = {bag['sample_id'] for bag in batch.bags}
    unknown = sorted(sample_ids - known)
    if unknown:
        raise ValueError('实测袋不在该盲样批中：' + '、'.join(unknown))
    if correction:
        unrecorded = sorted(sample_ids - set(batch.measurements))
        if unrecorded:
            raise HTTPException(409, '更正须针对已入账的袋：' + '、'.join(unrecorded))
    else:
        _require_unmeasured(batch, sample_ids)
    ledger = BatchLedger(batch_id=batch.id,
                         kind=EventAction.CORRECTIONS_RECORDED if correction else EventAction.MEASUREMENTS_RECORDED,
                         actor_id=actor.id, created_at=utc_stamp(),
                         payload={'rows': rows, 'correction': correction})
    session.add(ledger)
    session.flush()
    for row in rows:
        updated = dict(batch.measurements)
        updated.setdefault(row['sample_id'], {})
        updated[row['sample_id']] = {**updated[row['sample_id']], row['bench']: row['d50_um']}
        batch.measurements = updated
    batch.status = BatchStatus.UNBLINDED if batch.status == BatchStatus.SEALED else batch.status
    _recompute(session, batch)
    if correction and batch.decision and batch.decision.get('kind') == 'handover':
        # Rules say a late correction recomputes on the original predictions.
        batch.decision = {**batch.decision, 'pending_review': True}
        _reconcile_win(session, batch, actor)
        batch.decision = dict(batch.decision)
    elif correction and batch.decision:
        batch.decision = {**batch.decision, 'pending_review': True}
    record(session, EventAction.CORRECTIONS_RECORDED if correction else EventAction.MEASUREMENTS_RECORDED,
           batch.id, actor.id)
    session.commit()
    return batch_info(batch)


def _lineage(version: MapVersion, session, seen=None):
    """Every successor whose takeover lineage passes through `version`."""
    seen = seen if seen is not None else set()
    if version.id in seen:
        return []
    seen.add(version.id)
    descendants = []
    for other in session.scalars(select(MapVersion).where(MapVersion.defeated_version_id == version.id)
                                 .order_by(MapVersion.id)):
        descendants.append(other)
        descendants.extend(_lineage(other, session, seen))
    return descendants


def _stop_issuing(version, session, actor, reason):
    """Stop issuing new slips for a version; returns the affected serial ids."""
    if version.status in (VersionStatus.INCUMBENT, VersionStatus.CANDIDATE):
        version.status = VersionStatus.SUSPENDED
        record(session, 'version.suspended', version.id, actor.id)
        return True
    return False


def _reconcile_win(session, batch, actor):
    """Revoke a previously issued takeover when a correction changes the outcome.

    The stored predictions are reused unchanged; only the measured values move.
    """
    decision = batch.decision or {}
    evaluation = batch.evaluation or {}
    if decision.get('revoked') or evaluation.get('winner') == 'candidate':
        return
    incumbent = get_version(session, batch.incumbent_version_id)
    candidate = get_version(session, batch.candidate_version_id)
    _stop_issuing(candidate, session, actor, 'revoked winner')
    record(session, EventAction.WIN_REVOKED, batch.id, actor.id)
    successors = [version for version in _lineage(candidate, session)
                  if version.status in (VersionStatus.INCUMBENT, VersionStatus.CANDIDATE)]
    for successor in successors:
        _stop_issuing(successor, session, actor, 'downstream of revoked win')
    if incumbent.status != VersionStatus.INCUMBENT:
        incumbent.status = VersionStatus.INCUMBENT
    revoked_at = utc_stamp()
    batch.decision = {
        **decision,
        'revoked': True,
        'revoked_at': revoked_at,
        'revoked_successors': sorted({version.id for version in successors}),
        'note': '更正后原胜绩不成立，原候选版及其后继停发新单，待独立盲样复验',
    }
    batch.status = BatchStatus.REVOKED
    session.add(BatchLedger(batch_id=batch.id, kind=EventAction.WIN_REVOKED, actor_id=actor.id,
                            created_at=revoked_at,
                            payload={'revoked_version_id': candidate.id,
                                     'revoked_successors': batch.decision['revoked_successors']}))


def handover(session, batch_id, actor):
    """Take over and issue slips, or record the retention in processing order."""
    batch = session.scalar(select(BlindBatch).where(BlindBatch.id == batch_id).with_for_update())
    if batch is None:
        raise LookupError('找不到盲样批')
    if batch.status in (BatchStatus.DECIDED, BatchStatus.REVOKED) or batch.decision is not None:
        raise HTTPException(409, '该批已处理，不能重复接手')
    _recompute(session, batch)
    evaluation = batch.evaluation
    if not evaluation['complete']:
        raise HTTPException(409, '实测未全部入账，不能接手')
    if not evaluation['valid']:
        raise HTTPException(409, '本批不是有效评比：' + '；'.join(evaluation['reasons']))
    incumbent = get_version(session, batch.incumbent_version_id)
    candidate = get_version(session, batch.candidate_version_id)
    if incumbent.status != VersionStatus.INCUMBENT:
        raise HTTPException(409, '对手已不是当前在用版，本批不能发单')
    if candidate.status not in (VersionStatus.CANDIDATE, VersionStatus.SUSPENDED):
        raise HTTPException(409, '候选版已停发，本批不能发单')
    taken = evaluation['winner'] == 'candidate'
    decision = {
        'kind': 'handover' if taken else 'retain',
        'winner': evaluation['winner'],
        'reverification': batch.reverification,
        'at': utc_stamp(),
        'actor_id': actor.id,
        'note': evaluation['outcome_reason'],
        'slip': None,
    }
    if taken:
        incumbent.status = VersionStatus.SUPERSEDED
        candidate.status = VersionStatus.INCUMBENT
        candidate.defeated_version_id = incumbent.id
        decision['slip'] = blind.slip(batch.id, candidate.id,
                                      batch.predictions['candidate']['rows'], decision['at'])
    else:
        # Passing an independent re-verification reinstates a suspended version
        # as a candidate; it does not need to win to re-enter comparison.
        if batch.reverification and candidate.status == VersionStatus.SUSPENDED:
            candidate.status = VersionStatus.CANDIDATE
        decision['slip'] = blind.slip(batch.id, incumbent.id,
                                      batch.predictions['incumbent']['rows'], decision['at'])
    batch.status = BatchStatus.DECIDED
    batch.decision = decision
    session.add(BatchLedger(batch_id=batch.id, kind=EventAction.HANDOVER, actor_id=actor.id,
                            created_at=decision['at'], payload={'decision': decision['kind'],
                                                                'winner': decision['winner'],
                                                                'reverification': batch.reverification}))
    record(session, EventAction.HANDOVER, batch.id, actor.id)
    session.commit()
    return batch_info(batch)


def list_batches(session):
    statement = select(BlindBatch).order_by(BlindBatch.id.desc()).limit(100)
    return [{key: getattr(batch, key) for key in ('id', 'name', 'status', 'created_at',
                                                  'incumbent_version_id', 'candidate_version_id',
                                                  'reverification')} for batch in session.scalars(statement)]


def get_batch(session, batch_id):
    batch = session.get(BlindBatch, batch_id)
    if batch is None:
        raise LookupError('找不到盲样批')
    return batch


def ledger(session, batch_id):
    get_batch(session, batch_id)
    rows = session.scalars(select(BatchLedger).where(BatchLedger.batch_id == batch_id).order_by(BatchLedger.id))
    return [{'id': entry.id, 'kind': entry.kind, 'actor_id': entry.actor_id,
             'created_at': entry.created_at, 'payload': entry.payload} for entry in rows]


SLIP_COLUMNS = ('sample_id', 'test_d50_um', 'aligned_d50_um', 'status',
                'recommended_grade', 'next_action')


def issued_slip(session, batch_id):
    """Return the slip exactly as it was issued; corrections never rewrite it."""
    batch = get_batch(session, batch_id)
    slip = (batch.decision or {}).get('slip')
    if not slip:
        raise HTTPException(409, '该批尚未发单，暂无可下载的分档单')
    return slip
