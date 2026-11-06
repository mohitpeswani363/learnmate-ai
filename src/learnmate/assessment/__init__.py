"""Smart Assessment Engine (Module 3)."""

from .adaptive import BLOCK_SIZE, plan_next, score_responses
from .exam_analysis import analyse_subject, detect_trend, topic_performance, validate_point
from .models import (
    AnswerFeedback,
    AssessmentNeed,
    AssessmentPoint,
    AssessmentReport,
    DiagnosticSession,
    EvidenceType,
    EvidenceVerification,
    Granularity,
    Proficiency,
    Question,
    QuestionView,
    Reliability,
    Response,
    SkillDiagnosticResult,
    SkillEvidence,
    SkillProficiency,
    SubjectPerformance,
    TopicPerformance,
    Trend,
)
from .question_bank import QuestionBank, QuestionBankError
from .report import report_to_dict, summarise_report
from .service import AssessmentError, AssessmentService, normalise_topic

__all__ = [
    "BLOCK_SIZE", "AnswerFeedback", "AssessmentError", "AssessmentNeed", "AssessmentPoint", "AssessmentReport",
    "AssessmentService", "DiagnosticSession", "EvidenceType", "EvidenceVerification", "Granularity",
    "Proficiency", "Question", "QuestionBank", "QuestionBankError", "QuestionView", "Reliability", "Response",
    "SkillDiagnosticResult", "SkillEvidence", "SkillProficiency", "SubjectPerformance", "TopicPerformance",
    "Trend", "analyse_subject", "detect_trend", "normalise_topic", "plan_next", "report_to_dict",
    "score_responses", "summarise_report", "topic_performance", "validate_point",
]
