"""Insurance and company accounts: HTTP routes only. The rules live in `app.modules.pos.insurance_service`."""

from typing import Optional

from fastapi import APIRouter, Depends, Header, Query
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.security import get_current_user
from app.models import User
from app.modules.pos import insurance_service
from app.modules.pos.schemas import ClaimSettlementIn, ClaimSettlementReverseIn, CustomerPolicyIn, InsuranceCompanyIn

router = APIRouter()


@router.get("/api/insurance/companies")
def list_companies(include_inactive: bool = False, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    return insurance_service.list_companies(db, include_inactive, current_user)


@router.post("/api/insurance/companies")
def create_company(payload: InsuranceCompanyIn, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    return insurance_service.create_company(db, payload, current_user)


@router.put("/api/insurance/companies/{company_id}")
def update_company(company_id: int, payload: InsuranceCompanyIn, db: Session = Depends(get_db), current_user: User = Depends(get_current_user),
                   if_match: Optional[str] = Header(default=None)):
    return insurance_service.update_company(db, company_id, payload, current_user, if_match)


@router.get("/api/insurance/companies/{company_id}/statement")
def company_statement(company_id: int, date_from: Optional[str] = Query(None, alias="from"), date_to: Optional[str] = Query(None, alias="to"),
                      db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    return insurance_service.statement(db, company_id, date_from, date_to, current_user)


@router.post("/api/insurance/companies/{company_id}/settlements")
def settle_company(company_id: int, payload: ClaimSettlementIn, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    return insurance_service.settle(db, company_id, payload, current_user)


@router.post("/api/insurance/companies/{company_id}/settlements/{settlement_id}/reverse")
def reverse_settlement(company_id: int, settlement_id: int, payload: ClaimSettlementReverseIn,
                       db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """A bounced cheque or a returned transfer: the settlement stays in the history, marked and reasoned (#1981)."""
    return insurance_service.reverse_settlement(db, company_id, settlement_id, payload, current_user)


@router.get("/api/customers/{customer_id}/policies")
def customer_policies(customer_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    return insurance_service.list_policies(db, customer_id, current_user)


@router.post("/api/customers/{customer_id}/policies")
def add_policy(customer_id: int, payload: CustomerPolicyIn, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    return insurance_service.create_policy(db, customer_id, payload, current_user)


@router.put("/api/policies/{policy_id}")
def update_policy(policy_id: int, payload: CustomerPolicyIn, db: Session = Depends(get_db), current_user: User = Depends(get_current_user),
                  if_match: Optional[str] = Header(default=None)):
    return insurance_service.update_policy(db, policy_id, payload, current_user, if_match)


@router.get("/api/insurance/companies/{company_id}")
def get_company(company_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """One insurance company by id, or 404. Declared after /{company_id}/statement and /settlements."""
    return insurance_service.get_company(db, company_id, current_user)

