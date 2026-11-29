from fastapi import APIRouter
from fastapi.responses import Response

from src.controllers.dependencies import Actor, Admin, Db, Writer
from src.schemas.blind_batches import (BatchSeal, BatchSummary, MeasurementsIn,
                                       VersionCreate, VersionInfo)
from src.services import blind_batches
from src.utils.csv_files import write_rows

router = APIRouter()


@router.get('/versions', response_model=list[VersionInfo])
def list_versions(session: Db, actor: Actor):
    return blind_batches.versions(session)


@router.post('/versions', response_model=VersionInfo, status_code=201)
def create_version(payload: VersionCreate, session: Db, actor: Writer):
    return blind_batches.create_version(session, payload, actor)


@router.get('/batches', response_model=list[BatchSummary])
def list_batches(session: Db, actor: Writer):
    return blind_batches.list_batches(session)


@router.post('/batches', status_code=201)
def seal_batch(payload: BatchSeal, session: Db, actor: Writer):
    return blind_batches.seal_batch(session, payload, actor)


@router.get('/batches/{batch_id}')
def batch_detail(batch_id: int, session: Db, actor: Writer):
    return blind_batches.batch_info(blind_batches.get_batch(session, batch_id))


@router.get('/batches/{batch_id}/ledger')
def batch_ledger(batch_id: int, session: Db, actor: Writer):
    return blind_batches.ledger(session, batch_id)


@router.post('/batches/{batch_id}/measurements', status_code=201)
def record_measurements(batch_id: int, payload: MeasurementsIn, session: Db, actor: Writer):
    return blind_batches.record_measurements(session, batch_id, payload, actor)


@router.post('/batches/{batch_id}/corrections', status_code=201)
def record_corrections(batch_id: int, payload: MeasurementsIn, session: Db, actor: Writer):
    return blind_batches.record_measurements(session, batch_id, payload, actor, correction=True)


@router.post('/batches/{batch_id}/handover')
def handover(batch_id: int, session: Db, actor: Admin):
    return blind_batches.handover(session, batch_id, actor)


@router.get('/batches/{batch_id}/slip')
def slip(batch_id: int, session: Db, actor: Writer):
    issued = blind_batches.issued_slip(session, batch_id)
    body = write_rows(blind_batches.SLIP_COLUMNS, issued['rows'], protect_formulas=False)
    return Response(body, media_type='text/csv',
                    headers={'Content-Disposition': f'attachment; filename="batch-{batch_id}-slip.csv"'})
