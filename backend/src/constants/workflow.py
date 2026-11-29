from enum import StrEnum


class Role(StrEnum):
    ADMIN = 'admin'
    ANALYST = 'analyst'
    VIEWER = 'viewer'


class RunStatus(StrEnum):
    QUEUED = 'queued'
    RUNNING = 'running'
    COMPLETED = 'completed'
    FAILED = 'failed'


class Decision(StrEnum):
    APPROVED = 'approved'
    REJECTED = 'rejected'


class VersionStatus(StrEnum):
    """Lifecycle of one stored conversion (quantile-map) version."""

    INCUMBENT = 'incumbent'      # 在用版：可以发单
    CANDIDATE = 'candidate'      # 候选版：只能参加盲样评比
    SUPERSEDED = 'superseded'    # 正常被候选版替换
    SUSPENDED = 'suspended'      # 失去胜绩或被其牵连，停发新单待独立盲样复验


class BatchStatus(StrEnum):
    SEALED = 'sealed'            # 已封样：两套逐袋预测已存档，实测未入账
    UNBLINDED = 'unblinded'      # 实测已入账
    DECIDED = 'decided'          # 已接手/发单
    REVOKED = 'revoked'          # 更正后原胜绩被撤销


class SampleRole(StrEnum):
    SEALED = 'sealed'            # 盲样袋（用于 MAE 评比）
    TRANSFER = 'transfer'        # 待分档袋（用于发单）


class MeasurementKind(StrEnum):
    INITIAL = 'initial'
    CORRECTION = 'correction'


class EventAction(StrEnum):
    VERSION_CREATED = 'version.created'
    BATCH_SEALED = 'batch.sealed'
    MEASUREMENTS_RECORDED = 'batch.measurements'
    CORRECTIONS_RECORDED = 'batch.corrections'
    HANDOVER = 'batch.handover'
    WIN_REVOKED = 'batch.win_revoked'


BATCH_COLUMNS = ('stage', 'bench', 'sample_id', 'd50_um')
SEALED_STAGE = 'sealed'
