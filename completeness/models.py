"""Completeness evaluation data (ADR 0051): quizzes built from Wikidata, the runs that grade the live release against
them, and the site-wide corpus with each topic's mapping. Evaluation data about the content, like BranchMetric: no
fact on the site comes from these rows, so they carry no Revision trigger."""

from django.db import models


class QuizItem(models.Model):
    """One question a branch's quiz asks, with its answer: a Wikidata item, its dates and how famous it is."""

    class Kind(models.TextChoices):
        LEADER = "leader", "head of state or government"
        EVENT = "event", "war, treaty, revolution, election, disaster, significant event"
        FOUNDER = "founder", "founder or creator"
        PERSON = "person", "notable citizen or adherent"
        IDEA = "idea", "idea, influence or movement"

    branch = models.ForeignKey("timeline.Branch", on_delete=models.CASCADE, related_name="quiz_items")
    kind = models.CharField(max_length=10, choices=Kind.choices)
    qid = models.CharField(max_length=20, help_text="The answer's Wikidata id.")
    label = models.CharField(max_length=300)
    aliases = models.JSONField(default=list, blank=True)
    enwiki_title = models.CharField(max_length=300, blank=True)
    start = models.FloatField(null=True, blank=True, help_text="Year (fractional), the timeline's scale: negative is BCE.")
    end = models.FloatField(null=True, blank=True)
    sitelinks = models.PositiveIntegerField(default=0, help_text="Wikidata sitelinks: a proxy for how widely known it is.")
    weight = models.FloatField(default=1.0, help_text="Kind weight × (1 + log10(1 + sitelinks) / 3): completeness/rules.py.")
    question = models.CharField(max_length=500, help_text="Rendered from the kind's template, for people to read.")
    source = models.JSONField(default=dict, blank=True, help_text='Where it came from: {"query": template, "via": property, "anchor": QID, "office": label, "class": label}.')
    quiz_version = models.CharField(max_length=20)
    generated_at = models.DateTimeField(db_index=True)

    class Meta:
        ordering = ["branch", "-weight", "qid"]
        constraints = [models.UniqueConstraint(fields=["branch", "qid"], name="quizitem_branch_qid_uniq")]

    def __str__(self):
        return f"{self.branch_id}: {self.kind} {self.qid} {self.label}"


class QuizQuery(models.Model):
    """One request a quiz needs, with its answer (ADR 0055): a SPARQL template on one anchor, the details of the items
    an anchor's Wikipedia article links, or that article's links. Shared by every branch whose quiz asks the same
    thing, and kept, so a slow or failed request is asked again on its own instead of with its whole quiz."""

    class Lane(models.TextChoices):
        WDQS = "wdqs", "the Wikidata Query Service (rate-limited: job completeness_wdqs)"
        WIKI = "wiki", "the MediaWiki and Wikibase APIs (job completeness_quiz)"

    class Status(models.TextChoices):
        PENDING = "pending"
        OK = "ok"
        GIVEN_UP = "given_up", "given up (the quiz is built without it)"

    key = models.CharField(max_length=40, unique=True, help_text="sha1 of the lane and the request.")
    lane = models.CharField(max_length=4, choices=Lane.choices)
    anchor = models.CharField(max_length=20, help_text="The mapped Wikidata item it is about.")
    template = models.CharField(max_length=40, help_text="The quiz template (quiz.queries), or links / linked.")
    text = models.TextField(help_text="The SPARQL query; for links, the anchor's QID.")
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING, db_index=True)
    rows = models.JSONField(default=list, blank=True, help_text="The answer: SPARQL bindings, or for links the linked QIDs.")
    attempts = models.PositiveSmallIntegerField(default=0, help_text="Failed attempts since its last answer.")
    last_error = models.CharField(max_length=300, blank=True)
    last_ms = models.PositiveIntegerField(null=True, blank=True)
    next_try_at = models.DateTimeField(null=True, blank=True, db_index=True, help_text="A failed request waits until then.")
    settled_at = models.DateTimeField(null=True, blank=True, help_text="When it got its answer, or was given up.")
    wanted_at = models.DateTimeField(db_index=True, help_text="When a quiz last asked for it; unwanted rows are deleted.")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["id"]
        indexes = [models.Index(fields=["lane", "status", "next_try_at"], name="quizquery_lane_due")]

    def __str__(self):
        return f"{self.lane} {self.anchor} {self.template} ({self.status})"


class BranchQuiz(models.Model):
    """Where a branch's quiz stands (ADR 0055): the requests it waits on, and its last build."""

    class Status(models.TextChoices):
        WAITING = "waiting", "waiting on its requests"
        BUILT = "built"

    branch = models.OneToOneField("timeline.Branch", on_delete=models.CASCADE, related_name="quiz_state")
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.WAITING, db_index=True)
    anchors = models.JSONField(default=list, blank=True)
    start = models.FloatField()
    end = models.FloatField()
    keys = models.JSONField(default=list, blank=True, help_text="The QuizQuery keys this build needs.")
    planned_at = models.DateTimeField(help_text="When this build was planned.")
    built_at = models.DateTimeField(null=True, blank=True, db_index=True, help_text="When its QuizItem rows were last written.")
    items = models.PositiveSmallIntegerField(default=0)
    missing = models.JSONField(default=list, blank=True, help_text='Requests it was built without: ["Q142 leader_gov: HTTP 504", …].')
    quiz_version = models.CharField(max_length=20, blank=True)

    def __str__(self):
        return f"{self.branch_id} quiz ({self.status})"


class EvalRun(models.Model):
    """One grading of the live release: every branch (scope "full") or one ("branch:<slug>")."""

    scope = models.CharField(max_length=120, default="full")
    release_version = models.CharField(max_length=40, blank=True)
    quiz_version = models.CharField(max_length=20, blank=True)
    scoring_version = models.CharField(max_length=20, blank=True)
    started_at = models.DateTimeField(db_index=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    counts = models.JSONField(default=dict, blank=True)
    summary = models.JSONField(default=dict, blank=True, help_text='{"site": {"score", "letter", "by_status"}, "letters": {"A": n, …}, "ungraded": n, "unmapped": [slugs]}.')

    class Meta:
        ordering = ["-started_at", "-id"]

    def __str__(self):
        return f"{self.scope} @ {self.started_at:%Y-%m-%d %H:%M} ({self.release_version})"


class BranchGrade(models.Model):
    run = models.ForeignKey(EvalRun, on_delete=models.CASCADE, related_name="grades")
    branch = models.ForeignKey("timeline.Branch", on_delete=models.CASCADE, related_name="completeness_grades")
    score = models.FloatField(null=True, blank=True, help_text="0–100; null when ungraded (too few items).")
    letter = models.CharField(max_length=2, help_text="A, B, C, D, F, or — (ungraded).")
    items = models.PositiveIntegerField(default=0)
    outcomes = models.JSONField(default=dict, blank=True, help_text='{"hit": n, "elsewhere": n, "partial": n, "residue": n, "miss": n}.')
    previous_score = models.FloatField(null=True, blank=True)

    class Meta:
        ordering = ["run", "score"]
        constraints = [models.UniqueConstraint(fields=["run", "branch"], name="branchgrade_run_branch_uniq")]

    def __str__(self):
        return f"{self.branch_id} {self.letter} ({self.score})"


class ItemResult(models.Model):
    class Outcome(models.TextChoices):
        HIT = "hit"
        ELSEWHERE = "elsewhere"
        PARTIAL = "partial"
        RESIDUE = "residue"
        MISS = "miss"

    run = models.ForeignKey(EvalRun, on_delete=models.CASCADE, related_name="results")
    item = models.ForeignKey(QuizItem, on_delete=models.CASCADE, related_name="results")
    outcome = models.CharField(max_length=10, choices=Outcome.choices)
    score = models.FloatField(default=0.0)
    method = models.CharField(max_length=20, blank=True, help_text="qid, label, title_date, judged, or empty for a miss.")
    entry = models.CharField(max_length=120, blank=True, help_text="The matched entry's id in the snapshot.")
    candidates = models.JSONField(default=list, blank=True, help_text="For residue: up to 3 entry ids for the judge.")

    class Meta:
        constraints = [models.UniqueConstraint(fields=["run", "item"], name="itemresult_run_item_uniq")]


class Judgment(models.Model):
    """An LLM judge's verdict on a residue item (task kind judge_quiz), reused while its candidates are unchanged."""

    item = models.ForeignKey(QuizItem, on_delete=models.CASCADE, related_name="judgments")
    candidates_hash = models.CharField(max_length=64, help_text="sha256 of the candidate entries' title, date and text as the judge saw them.")
    verdict = models.CharField(max_length=12, choices=[("covered", "covered"), ("not_covered", "not covered")])
    entry = models.CharField(max_length=120, blank=True)
    note = models.CharField(max_length=500, blank=True)
    task = models.ForeignKey("work.AgentTask", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    judged_by = models.CharField(max_length=200)
    judged_at = models.DateTimeField()

    class Meta:
        constraints = [models.UniqueConstraint(fields=["item", "candidates_hash"], name="judgment_item_hash_uniq")]


class CorpusTopic(models.Model):
    """A topic of the site-wide corpus: a Wikidata class member above a sitelinks floor, or a vital article."""

    qid = models.CharField(max_length=20, unique=True)
    label = models.CharField(max_length=300)
    aliases = models.JSONField(default=list, blank=True)
    enwiki_title = models.CharField(max_length=300, blank=True)
    group = models.CharField(max_length=40, help_text="polity, faith, culture, war, movement, vital: the source group.")
    major = models.BooleanField(default=False)
    sitelinks = models.PositiveIntegerField(default=0)
    start = models.FloatField(null=True, blank=True)
    end = models.FloatField(null=True, blank=True)
    parts = models.JSONField(default=list, blank=True, help_text="QIDs it has as parts or subdivisions (P527, P150): split detection.")
    subjects = models.JSONField(default=list, blank=True, help_text='For a "History of X" article: X (P1269 facet of, P921 main subject).')
    sources = models.JSONField(default=list, blank=True, help_text='e.g. ["wikidata:Q3024240", "vital:Wikipedia:Vital articles/Level/4/History"].')
    corpus_version = models.CharField(max_length=20)
    refreshed_at = models.DateTimeField()

    class Meta:
        ordering = ["-major", "-sitelinks", "qid"]

    def __str__(self):
        return f"{self.qid} {self.label}"


class TopicMapping(models.Model):
    class Status(models.TextChoices):
        PRESENT = "present"
        SPLIT = "split"
        MERGED = "merged"
        MENTIONED = "mentioned"
        MISSING = "missing"

    run = models.ForeignKey(EvalRun, on_delete=models.CASCADE, related_name="mappings")
    topic = models.ForeignKey(CorpusTopic, on_delete=models.CASCADE, related_name="mappings")
    status = models.CharField(max_length=10, choices=Status.choices)
    branches = models.JSONField(default=list, blank=True, help_text="The branch slugs that hold it.")
    detail = models.JSONField(default=dict, blank=True, help_text="How it was decided: the rule, the matching items or events.")

    class Meta:
        constraints = [models.UniqueConstraint(fields=["run", "topic"], name="topicmapping_run_topic_uniq")]


class RewriteEdit(models.Model):
    """An edit of an existing event proposed by a completeness rewrite (a quiz fill_gap task; ADR 0051). Nothing
    canonical changes until the round's independent reviewer accepts it in an edit file (an additive edit) or, for a
    changing edit, the reviewer accepts it and then the owner approves it on the Review page."""

    class Kind(models.TextChoices):
        ADDITIVE = "additive", "adds text and cites, removes and rewords nothing"
        CHANGING = "changing", "changes or removes existing text, a title or a date"

    class Status(models.TextChoices):
        PROPOSED = "proposed", "waiting for the round's independent reviewer"
        REVIEWED = "reviewed", "the reviewer accepted it; held for the owner"
        APPLIED = "applied"
        REJECTED = "rejected"
        EXPIRED = "expired"

    task = models.ForeignKey("work.AgentTask", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    entry = models.CharField(max_length=120, db_index=True, help_text="The event's slug.")
    branch = models.CharField(max_length=120, blank=True)
    fields = models.JSONField(default=dict, blank=True, help_text="New values: title, text, when, y, end (only those that change).")
    before = models.JSONField(default=dict, blank=True, help_text="The same fields as they were when it was proposed.")
    add_cites = models.JSONField(default=list, blank=True, help_text="Cites to add: t, u, k, excerpt (verbatim, ≤ 25 words), method.")
    reason = models.TextField(blank=True)
    kind = models.CharField(max_length=10, choices=Kind.choices)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PROPOSED, db_index=True)
    proposed_by = models.CharField(max_length=200)
    reviewed_by = models.CharField(max_length=200, blank=True)
    reviewed_at = models.DateTimeField(null=True, blank=True)
    decided_by = models.CharField(max_length=200, blank=True)
    decided_at = models.DateTimeField(null=True, blank=True)
    note = models.TextField(blank=True)
    backlog = models.JSONField(default=dict, blank=True, help_text="The owner deferred it on the Review page: {by, at, note, action}.")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at", "id"]

    def op(self, reason: str) -> dict:
        """The edit-file op that applies it (timeline.edits `edit`)."""
        op = {"op": "edit", "entry": self.entry, "reason": reason, "rewrite_edit": self.pk}
        if self.fields:
            op["fields"] = dict(self.fields)
        if self.add_cites:
            op["add_cites"] = list(self.add_cites)
        return op

    def __str__(self):
        return f"rewrite edit #{self.pk} {self.entry} ({self.kind}, {self.status})"
