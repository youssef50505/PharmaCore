"""Insurance and company accounts: who pays part of an invoice, the share snapshot on each sale, and the settlements."""
from sqlalchemy import Boolean, Column, Date, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.orm import backref, relationship

from app.core.database import Base
from app.models.base import Money, local_now


class InsuranceCompany(Base):
    """An insurer or a contracting company (kind = insurer | company) that pays a share of its members' invoices."""
    __tablename__ = "insurance_companies"

    id = Column(Integer, primary_key=True, index=True)
    name_en = Column(String(140), nullable=False, unique=True)
    name_ar = Column(String(140), default="")
    kind = Column(String(20), nullable=False, default="insurer")
    phone = Column(String(40), default="")
    contact_person = Column(String(140), default="")
    default_coverage_pct = Column(Money, nullable=False, default=0.0)  # percent of the invoice the company pays, 0-100
    notes = Column(Text, default="")
    is_active = Column(Boolean, nullable=False, default=True)
    created_at = Column(DateTime, default=local_now)


class CustomerPolicy(Base):
    """A customer's membership with a company. Blank coverage/limit fall back to the company default / no limit."""
    __tablename__ = "customer_policies"

    id = Column(Integer, primary_key=True, index=True)
    customer_id = Column(Integer, ForeignKey("customers.id", ondelete="CASCADE"), nullable=False, index=True)
    company_id = Column(Integer, ForeignKey("insurance_companies.id"), nullable=False, index=True)
    member_no = Column(String(80), default="")
    coverage_pct = Column(Money, nullable=True)
    per_invoice_limit = Column(Money, nullable=True)  # most the company pays on one invoice (EGP)
    valid_from = Column(Date, nullable=True)
    valid_to = Column(Date, nullable=True)
    is_active = Column(Boolean, nullable=False, default=True)
    created_at = Column(DateTime, default=local_now)

    company = relationship("InsuranceCompany")


class SaleClaim(Base):
    """The company's share of one invoice, frozen at sale time. The company owes company_share - reversed - settled."""
    __tablename__ = "sale_claims"

    id = Column(Integer, primary_key=True, index=True)
    sale_id = Column(Integer, ForeignKey("sales.id", ondelete="CASCADE"), nullable=False, unique=True)
    company_id = Column(Integer, ForeignKey("insurance_companies.id"), nullable=False, index=True)
    policy_id = Column(Integer, ForeignKey("customer_policies.id"), nullable=True)
    member_no = Column(String(80), default="")
    coverage_pct = Column(Money, nullable=False, default=0.0)  # the percentage that applied (snapshot)
    company_share = Column(Money, nullable=False, default=0.0)
    customer_share = Column(Money, nullable=False, default=0.0)
    reversed_amount = Column(Money, nullable=False, default=0.0)  # taken off by returns
    settled_amount = Column(Money, nullable=False, default=0.0)  # paid by the company so far
    created_at = Column(DateTime, default=local_now, index=True)

    sale = relationship("Sale", backref=backref("claim", uselist=False))
    company = relationship("InsuranceCompany")


class ClaimSettlement(Base):
    """Money received from a company. It is applied to that company's oldest open claims first."""
    __tablename__ = "claim_settlements"

    id = Column(Integer, primary_key=True, index=True)
    company_id = Column(Integer, ForeignKey("insurance_companies.id"), nullable=False, index=True)
    amount = Column(Money, nullable=False)
    method = Column(String(40), default="bank")
    reference = Column(String(120), default="")
    note = Column(String(255), default="")
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    created_at = Column(DateTime, default=local_now, index=True)
    # the drawer that took the cash, when the company paid at the counter. NULL for a transfer or a cheque, for cash
    # that went to the safe, and for every settlement recorded before drawers were recorded: those stay out of every
    # drawer's expected cash, exactly as they were counted then.
    branch_id = Column(Integer, nullable=True, index=True)  # the drawer's branch (plain column, like sales.shift_id)
    shift_id = Column(Integer, nullable=True, index=True)   # the drawer that took the cash (NULL: the safe, or an older row)
    # A settlement can be taken back (#1981): a cheque bounces, a transfer is returned. The row stays - it is money
    # someone recorded and deleting it would erase what the shop believed - and these three say who undid it, when and
    # why. `reversed_at` is what the claim's settled figure, the statement and the ledger read: an allocation of a
    # reversed settlement stops counting, so the money goes back on the claim the same way it came off it.
    reversed_at = Column(DateTime, nullable=True, index=True)
    reversed_by = Column(Integer, nullable=True)  # plain column like branch_id/shift_id above: a user id, no FK to drop
    reversal_reason = Column(String(255), default="")

    company = relationship("InsuranceCompany")
    allocations = relationship("ClaimSettlementAllocation", cascade="all, delete-orphan", order_by="ClaimSettlementAllocation.id")


class ClaimSettlementAllocation(Base):
    __tablename__ = "claim_settlement_allocations"

    id = Column(Integer, primary_key=True, index=True)
    settlement_id = Column(Integer, ForeignKey("claim_settlements.id", ondelete="CASCADE"), nullable=False, index=True)
    claim_id = Column(Integer, ForeignKey("sale_claims.id"), nullable=False, index=True)
    amount = Column(Money, nullable=False)
