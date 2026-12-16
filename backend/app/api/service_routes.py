"""Service/support tickets with SLA tracking.

Every write is permission-protected (`data:write`) and every read/write is
scoped to the authenticated principal's company (`require_company_access`);
platform super admins may operate cross-company. SLA deadlines are derived
from priority at creation and recomputed when priority changes.
"""
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.api.finance_routes import _audit
from app.api.tenant import require_company_access
from app.core.db import get_db
from app.core.timeutil import utcnow
from app.domain.models import (
    KnowledgeArticle,
    NumberSequence,
    Party,
    ServiceTicket,
    ServiceTicketComment,
    TicketFeedback,
)
from app.domain.service_rules import sla_deadlines, sla_state, transition_status
from app.security.service import require_permission

router = APIRouter(prefix="/api/v1/service", tags=["service"])

Priority = Literal["low", "medium", "high", "critical"]


class ServiceTicketCreate(BaseModel):
    company_id: int
    subject: str = Field(min_length=3, max_length=200)
    description: str = ""
    category: str = Field(default="general", max_length=60)
    priority: Priority = "medium"
    customer_id: int | None = None
    assigned_to: str = Field(default="", max_length=120)


class ServiceTicketPatch(BaseModel):
    status: Literal["open", "in_progress", "resolved", "closed"] | None = None
    priority: Priority | None = None
    assigned_to: str | None = Field(default=None, max_length=120)
    category: str | None = Field(default=None, max_length=60)
    description: str | None = None


class TicketCommentCreate(BaseModel):
    body: str = Field(min_length=1, max_length=4000)
    internal: bool = False


def _next_number(db: Session, company_id: int) -> str:
    seq = db.scalar(select(NumberSequence).where(
        NumberSequence.company_id == company_id, NumberSequence.document_type == "service_ticket"))
    if not seq:
        raise HTTPException(409, "Number sequence not configured for service_ticket")
    return seq.issue()


def _sla(ticket: ServiceTicket) -> dict:
    return sla_state(ticket.sla_response_due, ticket.sla_resolution_due,
                     ticket.first_response_at, ticket.resolved_at, ticket.status, utcnow())


def _ticket_view(ticket: ServiceTicket, with_comments: bool = False) -> dict:
    view = {
        "id": ticket.id, "company_id": ticket.company_id, "number": ticket.number,
        "subject": ticket.subject, "description": ticket.description, "category": ticket.category,
        "priority": ticket.priority, "status": ticket.status, "customer_id": ticket.customer_id,
        "assigned_to": ticket.assigned_to, "created_by": ticket.created_by,
        "sla_response_due": ticket.sla_response_due, "sla_resolution_due": ticket.sla_resolution_due,
        "first_response_at": ticket.first_response_at, "resolved_at": ticket.resolved_at,
        "closed_at": ticket.closed_at, "created_at": ticket.created_at,
        "sla": _sla(ticket),
    }
    if with_comments:
        view["comments"] = [{"id": c.id, "author": c.author, "body": c.body,
                             "internal": c.internal, "created_at": c.created_at}
                            for c in sorted(ticket.comments, key=lambda x: x.id)]
    return view


@router.post("/tickets")
def create_ticket(data: ServiceTicketCreate, db: Session = Depends(get_db),
                  principal=Depends(require_permission("data:write"))):
    require_company_access(principal, data.company_id)
    if data.customer_id is not None:
        customer = db.get(Party, data.customer_id)
        if not customer or customer.company_id != data.company_id:
            raise HTTPException(404, "Customer not found for company")
    created_at = utcnow()
    response_due, resolution_due = sla_deadlines(data.priority, created_at)
    ticket = ServiceTicket(
        company_id=data.company_id, number=_next_number(db, data.company_id),
        subject=data.subject.strip(), description=data.description, category=data.category,
        priority=data.priority, customer_id=data.customer_id, assigned_to=data.assigned_to.strip(),
        created_by=str(principal["sub"]), sla_response_due=response_due,
        sla_resolution_due=resolution_due, created_at=created_at)
    db.add(ticket); db.flush()
    _audit(db, "create", "service_ticket", ticket.id, ticket.number,
           actor=str(principal["sub"]), company_id=data.company_id)
    db.commit(); db.refresh(ticket)
    return _ticket_view(ticket)


@router.get("/tickets")
def list_tickets(company_id: int, status: str | None = None, priority: str | None = None,
                 assigned_to: str | None = None, breached: bool | None = None,
                 db: Session = Depends(get_db), principal=Depends(require_permission("data:view"))):
    require_company_access(principal, company_id)
    q = select(ServiceTicket).where(ServiceTicket.company_id == company_id)
    if status: q = q.where(ServiceTicket.status == status)
    if priority: q = q.where(ServiceTicket.priority == priority)
    if assigned_to: q = q.where(ServiceTicket.assigned_to == assigned_to)
    rows = [_ticket_view(t) for t in db.scalars(q.order_by(ServiceTicket.id.desc())).all()]
    if breached is not None:
        rows = [row for row in rows if row["sla"]["breached"] is breached]
    return rows


@router.get("/tickets/{ticket_id}")
def get_ticket(ticket_id: int, db: Session = Depends(get_db),
               principal=Depends(require_permission("data:view"))):
    ticket = db.scalar(select(ServiceTicket).options(selectinload(ServiceTicket.comments))
                       .where(ServiceTicket.id == ticket_id))
    if not ticket:
        raise HTTPException(404, "Ticket not found")
    require_company_access(principal, ticket.company_id)
    return _ticket_view(ticket, with_comments=True)


@router.patch("/tickets/{ticket_id}")
def update_ticket(ticket_id: int, data: ServiceTicketPatch, db: Session = Depends(get_db),
                  principal=Depends(require_permission("data:write"))):
    ticket = db.get(ServiceTicket, ticket_id)
    if not ticket:
        raise HTTPException(404, "Ticket not found")
    require_company_access(principal, ticket.company_id)
    if data.status is not None and data.status != ticket.status:
        try:
            new_status = transition_status(ticket.status, data.status)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
        ticket.status = new_status
        if new_status == "resolved":
            ticket.resolved_at = utcnow()
        elif new_status == "closed":
            ticket.closed_at = utcnow()
        elif new_status == "in_progress":
            ticket.resolved_at = None; ticket.closed_at = None
    if data.priority is not None and data.priority != ticket.priority:
        ticket.priority = data.priority
        ticket.sla_response_due, ticket.sla_resolution_due = sla_deadlines(data.priority, ticket.created_at)
    if data.assigned_to is not None: ticket.assigned_to = data.assigned_to.strip()
    if data.category is not None: ticket.category = data.category
    if data.description is not None: ticket.description = data.description
    _audit(db, "update", "service_ticket", ticket.id, ticket.number,
           actor=str(principal["sub"]), company_id=ticket.company_id)
    db.commit(); db.refresh(ticket)
    return _ticket_view(ticket)


@router.post("/tickets/{ticket_id}/comments")
def add_comment(ticket_id: int, data: TicketCommentCreate, db: Session = Depends(get_db),
                principal=Depends(require_permission("data:write"))):
    ticket = db.get(ServiceTicket, ticket_id)
    if not ticket:
        raise HTTPException(404, "Ticket not found")
    require_company_access(principal, ticket.company_id)
    if ticket.status in {"closed"}:
        raise HTTPException(409, "Closed tickets do not accept comments; reopen the ticket first")
    comment = ServiceTicketComment(ticket_id=ticket.id, author=str(principal["sub"]),
                                   body=data.body, internal=data.internal)
    db.add(comment)
    now = utcnow()
    # The first agent response records SLA response time and starts work.
    if ticket.first_response_at is None and not data.internal:
        ticket.first_response_at = now
        if ticket.status == "open":
            ticket.status = "in_progress"
    _audit(db, "comment", "service_ticket", ticket.id, ticket.number,
           actor=str(principal["sub"]), company_id=ticket.company_id)
    db.commit(); db.refresh(comment)
    return {"id": comment.id, "ticket_id": comment.ticket_id, "author": comment.author,
            "body": comment.body, "internal": comment.internal, "created_at": comment.created_at}


@router.get("/tickets/{ticket_id}/comments")
def list_comments(ticket_id: int, db: Session = Depends(get_db),
                  principal=Depends(require_permission("data:view"))):
    ticket = db.get(ServiceTicket, ticket_id)
    if not ticket:
        raise HTTPException(404, "Ticket not found")
    require_company_access(principal, ticket.company_id)
    rows = db.scalars(select(ServiceTicketComment).where(
        ServiceTicketComment.ticket_id == ticket.id).order_by(ServiceTicketComment.id)).all()
    return [{"id": c.id, "author": c.author, "body": c.body, "internal": c.internal,
             "created_at": c.created_at} for c in rows]


# ---------------------------------------------------------------------------
# Knowledge base
# ---------------------------------------------------------------------------
class KnowledgeArticleCreate(BaseModel):
    company_id: int
    title: str = Field(min_length=3, max_length=200)
    body: str = Field(min_length=1)
    category: str = Field(default="general", max_length=60)
    status: Literal["draft", "published"] = "draft"


class KnowledgeArticlePatch(BaseModel):
    title: str | None = Field(default=None, min_length=3, max_length=200)
    body: str | None = Field(default=None, min_length=1)
    category: str | None = Field(default=None, max_length=60)
    status: Literal["draft", "published"] | None = None


def _can_write_kb(principal: dict) -> bool:
    perms = set(principal.get("permissions") or [])
    return bool(perms & {"data:write", "admin:*", "super_admin:*"})


def _kb_view(article: KnowledgeArticle) -> dict:
    return {"id": article.id, "company_id": article.company_id, "title": article.title,
            "body": article.body, "category": article.category, "status": article.status,
            "author": article.author, "view_count": article.view_count,
            "created_at": article.created_at, "updated_at": article.updated_at}


@router.post("/kb/articles")
def create_kb_article(data: KnowledgeArticleCreate, db: Session = Depends(get_db),
                      principal=Depends(require_permission("data:write"))):
    require_company_access(principal, data.company_id)
    article = KnowledgeArticle(company_id=data.company_id, title=data.title.strip(), body=data.body,
                               category=data.category, status=data.status,
                               author=str(principal["sub"]))
    db.add(article); db.flush()
    _audit(db, "create", "kb_article", article.id, article.title,
           actor=str(principal["sub"]), company_id=data.company_id)
    db.commit(); db.refresh(article)
    return _kb_view(article)


@router.get("/kb/articles")
def list_kb_articles(company_id: int, category: str | None = None, q: str | None = None,
                     status: str | None = None, db: Session = Depends(get_db),
                     principal=Depends(require_permission("data:view"))):
    require_company_access(principal, company_id)
    # Readers see published articles; drafts/archived require write access.
    wanted = status or "published"
    if wanted != "published" and not _can_write_kb(principal):
        raise HTTPException(403, "Only writers can list non-published articles")
    query = select(KnowledgeArticle).where(
        KnowledgeArticle.company_id == company_id, KnowledgeArticle.status == wanted)
    if category:
        query = query.where(KnowledgeArticle.category == category)
    rows = db.scalars(query.order_by(KnowledgeArticle.title)).all()
    if q:
        needle = q.lower()
        rows = [a for a in rows if needle in a.title.lower() or needle in a.body.lower()]
    return [_kb_view(a) for a in rows]


@router.get("/kb/articles/{article_id}")
def get_kb_article(article_id: int, db: Session = Depends(get_db),
                   principal=Depends(require_permission("data:view"))):
    article = db.get(KnowledgeArticle, article_id)
    if not article:
        raise HTTPException(404, "Knowledge article not found")
    require_company_access(principal, article.company_id)
    if article.status != "published" and not _can_write_kb(principal):
        raise HTTPException(404, "Knowledge article not found")
    article.view_count = (article.view_count or 0) + 1
    db.commit(); db.refresh(article)
    return _kb_view(article)


@router.patch("/kb/articles/{article_id}")
def update_kb_article(article_id: int, data: KnowledgeArticlePatch, db: Session = Depends(get_db),
                      principal=Depends(require_permission("data:write"))):
    article = db.get(KnowledgeArticle, article_id)
    if not article:
        raise HTTPException(404, "Knowledge article not found")
    require_company_access(principal, article.company_id)
    if data.title is not None: article.title = data.title.strip()
    if data.body is not None: article.body = data.body
    if data.category is not None: article.category = data.category
    if data.status is not None: article.status = data.status
    _audit(db, "update", "kb_article", article.id, article.title,
           actor=str(principal["sub"]), company_id=article.company_id)
    db.commit(); db.refresh(article)
    return _kb_view(article)


@router.delete("/kb/articles/{article_id}")
def delete_kb_article(article_id: int, db: Session = Depends(get_db),
                      principal=Depends(require_permission("data:write"))):
    article = db.get(KnowledgeArticle, article_id)
    if not article:
        raise HTTPException(404, "Knowledge article not found")
    require_company_access(principal, article.company_id)
    _audit(db, "delete", "kb_article", article.id, article.title,
           actor=str(principal["sub"]), company_id=article.company_id)
    db.delete(article); db.commit()
    return {"deleted": True, "id": article_id}


# ---------------------------------------------------------------------------
# CSAT feedback
# ---------------------------------------------------------------------------
class TicketFeedbackCreate(BaseModel):
    rating: int = Field(ge=1, le=5)
    comment: str = Field(default="", max_length=2000)


def _feedback_view(feedback: TicketFeedback) -> dict:
    return {"id": feedback.id, "ticket_id": feedback.ticket_id, "rating": feedback.rating,
            "comment": feedback.comment, "created_by": feedback.created_by,
            "created_at": feedback.created_at}


@router.post("/tickets/{ticket_id}/feedback")
def submit_ticket_feedback(ticket_id: int, data: TicketFeedbackCreate, db: Session = Depends(get_db),
                           principal=Depends(require_permission("data:view"))):
    """Record (or replace) the customer's CSAT rating for a finished ticket."""
    ticket = db.get(ServiceTicket, ticket_id)
    if not ticket:
        raise HTTPException(404, "Ticket not found")
    require_company_access(principal, ticket.company_id)
    if ticket.status not in {"resolved", "closed"}:
        raise HTTPException(409, "CSAT feedback is collected after the ticket is resolved or closed")
    feedback = db.scalar(select(TicketFeedback).where(TicketFeedback.ticket_id == ticket.id))
    if feedback is None:
        feedback = TicketFeedback(company_id=ticket.company_id, ticket_id=ticket.id,
                                  rating=data.rating, comment=data.comment,
                                  created_by=str(principal["sub"]))
        db.add(feedback)
    else:
        feedback.rating = data.rating
        feedback.comment = data.comment
        feedback.created_by = str(principal["sub"])
    db.flush()
    _audit(db, "feedback", "service_ticket", ticket.id, f"rating={data.rating}",
           actor=str(principal["sub"]), company_id=ticket.company_id)
    db.commit(); db.refresh(feedback)
    return _feedback_view(feedback)


@router.get("/tickets/{ticket_id}/feedback")
def get_ticket_feedback(ticket_id: int, db: Session = Depends(get_db),
                        principal=Depends(require_permission("data:view"))):
    ticket = db.get(ServiceTicket, ticket_id)
    if not ticket:
        raise HTTPException(404, "Ticket not found")
    require_company_access(principal, ticket.company_id)
    feedback = db.scalar(select(TicketFeedback).where(TicketFeedback.ticket_id == ticket.id))
    if not feedback:
        raise HTTPException(404, "No feedback recorded for this ticket")
    return _feedback_view(feedback)


@router.get("/csat-summary")
def csat_summary(company_id: int, db: Session = Depends(get_db),
                 principal=Depends(require_permission("data:view"))):
    require_company_access(principal, company_id)
    feedbacks = db.scalars(select(TicketFeedback).where(
        TicketFeedback.company_id == company_id)).all()
    from sqlalchemy import func as _func
    finished = db.scalar(select(_func.count(ServiceTicket.id)).where(
        ServiceTicket.company_id == company_id,
        ServiceTicket.status.in_(["resolved", "closed"]))) or 0
    ratings = [f.rating for f in feedbacks]
    average = round(sum(ratings) / len(ratings), 2) if ratings else 0.0
    distribution = {str(star): ratings.count(star) for star in range(1, 6)}
    response_rate = round(100.0 * len(feedbacks) / finished, 1) if finished else 0.0
    rows = [
        {"metric": "Average rating (of 5)", "value": str(average)},
        {"metric": "Responses", "value": str(len(feedbacks))},
        {"metric": "Resolved / closed tickets", "value": str(finished)},
        {"metric": "Response rate %", "value": str(response_rate)},
        {"metric": "5-star responses", "value": str(distribution["5"])},
        {"metric": "1-star responses", "value": str(distribution["1"])},
    ]
    return {"company_id": company_id, "average_rating": average,
            "response_count": len(feedbacks), "finished_ticket_count": finished,
            "response_rate_pct": response_rate, "distribution": distribution, "rows": rows}
