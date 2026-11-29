"""Read-only liquidity tools: incentive-program scanner and account-wide order monitor."""
from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from kalshi_workstation.core.exchange.programs import ProgramCatalog
from . import analysis as liquidity_analytics
from . import orders

router = APIRouter()

def get_programs(request: Request):
    return request.app.state.programs


@router.get("/api/liquidity/scan")
def api_liquidity_scan(series: str = "", tickers: str = "", my_size: int = 100, top: int = 30,
                       programs: ProgramCatalog = Depends(get_programs)):
    """Rank incentivized markets by estimated daily reward (upper bound)."""
    ser = [s.strip().upper() for s in series.split(",") if s.strip()] or None
    tks = [t.strip().upper() for t in tickers.split(",") if t.strip()] or None
    if not len(programs) and not programs.refresh():
        return JSONResponse({"error": f"Incentive programs unavailable: {programs.error}"}, status_code=503)
    try:
        rows = liquidity_analytics.scan(programs.snapshot().values(), tickers=tks, series=ser,
                                        my_size=my_size, top=top)
        return {"rows": rows}
    except Exception as e:
        return JSONResponse({"error": str(e)}, status_code=500)


@router.get("/api/liquidity/orders")
def api_liquidity_orders(programs: ProgramCatalog = Depends(get_programs)):
    """Every resting order on the account with its top-of-book status, queue position,
    and estimated incentive reward."""
    try:
        return orders.resting_order_report(programs)
    except Exception as e:
        return JSONResponse({"error": str(e)}, status_code=500)
