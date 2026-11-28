"""Historical polling research corpus and pollster ratings (improvements.txt 2026-10-22 plan "POLLS DROPDOWN, 1-5 POLLSTER GRADES...", Stage B).

Deliberately a separate module with its own tables, NOT linked to Race/Candidate/Office: importing years of history must never alter a current map or a live-updater
selection. Everything keeps its provenance (source, source id, file hash, license) and every rating is stored under a version so a bad run can be rolled back.
Percentages are 0-1 fractions here (the source files use 0-100; importers convert); evaluation errors are stored in percentage POINTS.
"""
from datetime import date, datetime, timezone

from sqlalchemy import Boolean, Date, DateTime, Float, ForeignKey, Index, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base


class Pollster(Base):
    """A polling organization with a stable canonical id. Firm, sponsor/publisher and fieldwork provider are distinct rows; a joint release is one survey."""

    __tablename__ = "pollsters"

    id: Mapped[str] = mapped_column(String, primary_key=True)                     # canonical id, e.g. "fte:391"
    name: Mapped[str] = mapped_column(String, nullable=False)                     # display name (the source's own label)
    kind: Mapped[str] = mapped_column(String, nullable=False, default="firm")     # firm | sponsor | fieldwork | partnership
    country: Mapped[str | None] = mapped_column(String, nullable=True)            # ISO3 of the polls it is graded on (None until known)
    source: Mapped[str] = mapped_column(String, nullable=False)                   # where this identity comes from, e.g. "fivethirtyeight"
    source_id: Mapped[str | None] = mapped_column(String, nullable=True)
    aapor_roper: Mapped[bool | None] = mapped_column(Boolean, nullable=True)     # AAPOR Transparency Initiative / Roper member flag as published: a disclosure signal, not accuracy
    active: Mapped[bool | None] = mapped_column(Boolean, nullable=True)           # still publishing polls, as published by the source

    aliases: Mapped[list["PollsterAlias"]] = relationship(back_populates="pollster")


class PollsterAlias(Base):
    """A label as stored in the app (SQL polls or static files) -> a reviewed organization. Every alias needs evidence; no fuzzy matching ever creates one."""

    __tablename__ = "pollster_aliases"
    __table_args__ = (UniqueConstraint("label", "valid_from", name="uq_pollster_alias_label_period"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    pollster_id: Mapped[str] = mapped_column(ForeignKey("pollsters.id"), nullable=False)
    label: Mapped[str] = mapped_column(String, nullable=False)                    # the original display label, preserved exactly
    evidence_type: Mapped[str] = mapped_column(String, nullable=False)            # exact_name_in_source | reviewed_by_owner | published_rename ...
    evidence_note: Mapped[str] = mapped_column(String, nullable=False)
    valid_from: Mapped[date | None] = mapped_column(Date, nullable=True)          # name-change period (None = unbounded)
    valid_to: Mapped[date | None] = mapped_column(Date, nullable=True)

    pollster: Mapped["Pollster"] = relationship(back_populates="aliases")


class HistoricalOutcome(Base):
    """The actual result a historical question is scored against: one row per contest target (election + ballot + jurisdiction)."""

    __tablename__ = "historical_outcomes"

    contest_id: Mapped[str] = mapped_column(String, primary_key=True)             # e.g. "fte:race:1"
    cycle: Mapped[str] = mapped_column(String, nullable=False)
    election_date: Mapped[date] = mapped_column(Date, nullable=False)
    country: Mapped[str] = mapped_column(String, nullable=False)
    ballot: Mapped[str] = mapped_column(String, nullable=False)                   # e.g. "Sen-G" (office + primary/general); generic ballot is "House-G-US"
    location: Mapped[str] = mapped_column(String, nullable=False)
    cand1_name: Mapped[str] = mapped_column(String, nullable=False)
    cand1_party: Mapped[str | None] = mapped_column(String, nullable=True)
    cand1_actual: Mapped[float] = mapped_column(Float, nullable=False)            # 0-1 fraction of the actual vote
    cand2_name: Mapped[str] = mapped_column(String, nullable=False)
    cand2_party: Mapped[str | None] = mapped_column(String, nullable=True)
    cand2_actual: Mapped[float] = mapped_column(Float, nullable=False)
    known_on: Mapped[date] = mapped_column(Date, nullable=False)                  # when the result counts as known for training cutoffs (see source_note)
    source: Mapped[str] = mapped_column(String, nullable=False)
    source_note: Mapped[str | None] = mapped_column(String, nullable=True)        # e.g. the source gives no certification date, so the election date is used


class HistoricalSurvey(Base):
    """One fielded sample (a survey). Several questions/contests may hang off it; syndicated copies and re-imports share the same source survey id."""

    __tablename__ = "historical_surveys"
    __table_args__ = (UniqueConstraint("source", "source_survey_id", name="uq_historical_survey_source"), Index("ix_historical_surveys_pollster", "pollster_id"))

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    source: Mapped[str] = mapped_column(String, nullable=False)
    source_survey_id: Mapped[str] = mapped_column(String, nullable=False)
    pollster_id: Mapped[str] = mapped_column(ForeignKey("pollsters.id"), nullable=False)
    label: Mapped[str] = mapped_column(String, nullable=False)                    # the label exactly as published
    field_date: Mapped[date | None] = mapped_column(Date, nullable=True)          # the source's own date (median field date for the FiveThirtyEight corpus), None when unknown
    field_date_kind: Mapped[str | None] = mapped_column(String, nullable=True)    # "median_field_date" | "field_end_date" -- horizons inherit this limitation
    methodology: Mapped[str | None] = mapped_column(String, nullable=True)
    partisan: Mapped[str | None] = mapped_column(String, nullable=True)           # internal/partisan-poll flag as published (D/R/I) -- disclosed metadata only
    sample_size: Mapped[int | None] = mapped_column(Integer, nullable=True)
    source_file_sha256: Mapped[str | None] = mapped_column(String, nullable=True)
    imported_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=lambda: datetime.now(timezone.utc).replace(tzinfo=None))

    pollster: Mapped["Pollster"] = relationship()
    questions: Mapped[list["HistoricalQuestion"]] = relationship(back_populates="survey")


class HistoricalQuestion(Base):
    """One vote-intention question from a survey, already matched to its contest target (top-two finishers, raw published shares)."""

    __tablename__ = "historical_questions"
    __table_args__ = (UniqueConstraint("source", "source_question_id", name="uq_historical_question_source"), Index("ix_historical_questions_contest", "contest_id"))

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    source: Mapped[str] = mapped_column(String, nullable=False)
    source_question_id: Mapped[str] = mapped_column(String, nullable=False)
    survey_id: Mapped[int] = mapped_column(ForeignKey("historical_surveys.id"), nullable=False)
    contest_id: Mapped[str] = mapped_column(ForeignKey("historical_outcomes.contest_id"), nullable=False)
    cand1_pct: Mapped[float | None] = mapped_column(Float, nullable=True)        # 0-1 fraction as published; None = not reported (never zero)
    cand2_pct: Mapped[float | None] = mapped_column(Float, nullable=True)

    survey: Mapped["HistoricalSurvey"] = relationship(back_populates="questions")


class PollEvaluation(Base):
    """The scored (or excluded-with-a-reason) comparison of one historical question with its outcome, for one evaluation-method version."""

    __tablename__ = "poll_evaluations"
    __table_args__ = (UniqueConstraint("question_id", "method_version", name="uq_poll_evaluation"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    question_id: Mapped[int] = mapped_column(ForeignKey("historical_questions.id"), nullable=False)
    method_version: Mapped[str] = mapped_column(String, nullable=False)
    eligible: Mapped[bool] = mapped_column(Boolean, nullable=False)
    exclusion_reason: Mapped[str | None] = mapped_column(String, nullable=True)
    horizon_days: Mapped[int | None] = mapped_column(Integer, nullable=True)
    horizon: Mapped[str | None] = mapped_column(String, nullable=True)
    basis: Mapped[str | None] = mapped_column(String, nullable=True)
    poll_margin_pp: Mapped[float | None] = mapped_column(Float, nullable=True)
    result_margin_pp: Mapped[float | None] = mapped_column(Float, nullable=True)
    signed_error_pp: Mapped[float | None] = mapped_column(Float, nullable=True)


class RatingVersion(Base):
    """One published set of ratings. Exactly one version is active; activation is a single row update so readers never see a mixture, and the previous one is kept."""

    __tablename__ = "rating_versions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=lambda: datetime.now(timezone.utc).replace(tzinfo=None))
    cutoff: Mapped[date] = mapped_column(Date, nullable=False)                    # only outcomes known by this date trained it
    method_version: Mapped[str] = mapped_column(String, nullable=False)
    data_note: Mapped[str] = mapped_column(String, nullable=False)                # what data it was built from (sources, coverage dates, known gaps)
    pollsters: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    # RMS margin points by which the average of a contest's final-three-weeks polls has historically missed (see systematic_miss_pp); None = not computed
    systematic_miss_pp: Mapped[float | None] = mapped_column(Float, nullable=True)
    systematic_contests: Mapped[int | None] = mapped_column(Integer, nullable=True)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)


class PollsterRatingSnapshot(Base):
    """A pollster's rating in one context under one rating version."""

    __tablename__ = "pollster_rating_snapshots"
    __table_args__ = (UniqueConstraint("version_id", "pollster_id", "context", name="uq_rating_snapshot"), Index("ix_rating_snapshot_lookup", "version_id", "context"))

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    version_id: Mapped[int] = mapped_column(ForeignKey("rating_versions.id"), nullable=False)
    pollster_id: Mapped[str] = mapped_column(ForeignKey("pollsters.id"), nullable=False)
    context: Mapped[str] = mapped_column(String, nullable=False)                  # country + ballot/metric basis, e.g. "USA:Pres-G"
    grade: Mapped[int | None] = mapped_column(Integer, nullable=True)             # 1-5; None = not yet graded
    status: Mapped[str] = mapped_column(String, nullable=False)                   # ESTABLISHED | PROVISIONAL | NOT_YET_GRADED
    grade_score: Mapped[float | None] = mapped_column(Float, nullable=True)       # the grade to the hundredth, 1.00-5.00 (grade is its integer form)
    relative_error: Mapped[float | None] = mapped_column(Float, nullable=True)
    n_eff: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    contests: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    cycles: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    surveys: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    mean_abs_error_pp: Mapped[float | None] = mapped_column(Float, nullable=True)
    rmse_pp: Mapped[float | None] = mapped_column(Float, nullable=True)
    median_abs_error_pp: Mapped[float | None] = mapped_column(Float, nullable=True)
    signed_bias_pp: Mapped[float | None] = mapped_column(Float, nullable=True)
    political_lean: Mapped[float | None] = mapped_column(Float, nullable=True)   # -1 heavily Democratic .. 0 neutral .. +1 heavily Republican; None = no same-race peers to measure against
    multiplier: Mapped[float] = mapped_column(Float, nullable=False)
    first_survey_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    last_survey_date: Mapped[date | None] = mapped_column(Date, nullable=True)

    pollster: Mapped["Pollster"] = relationship()
