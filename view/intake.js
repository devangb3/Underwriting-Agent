const find = (id) => document.getElementById(id);

const form = find("intake-form");
const message = find("message");
const fileInput = find("attachment");
const composer = form.querySelector(".composer");
const transcript = find("transcript");
const introduction = transcript.firstElementChild.cloneNode(true);
const send = find("send");
const reset = find("reset");
const attach = find("attach-button");
const remove = find("remove-file");
const download = find("download");
const reviewButton = find("review");
const reviewDate = find("review-date");
const reviewSpinner = find("review-spinner");
const reviewButtonLabel = find("review-button-label");
const exampleButtons = [...document.querySelectorAll("[data-example]")];

const acceptedExtensions = new Set(["pdf", "png", "jpg", "jpeg", "webp", "txt"]);
const stages = ["intake", "enrichment", "risk_scoring", "recommendation"];
const stageLabels = {
  intake: "Intake",
  enrichment: "Records check",
  risk_scoring: "Risk score",
  recommendation: "Decision",
};
const defaultStageDescriptions = {
  intake: "Collecting claims",
  enrichment: "Verify records",
  risk_scoring: "Rubric R1",
  recommendation: "Policy memo",
};

const repairLabels = {
  date_needed: "Repair reported, date needed",
  not_repaired: "No repair reported",
  unknown: "Applicant is unsure",
};

const propertyLabels = {
  premises: "Premises",
  cooking_equipment: "Cooking methods and active equipment",
  fire_controls: "Fire protection and coverage",
  inspection_test: "Inspection and test findings",
  exhaust_service: "Hood and duct service",
  loss_history: "Fire-loss history",
  loss_period: "Loss-history period",
  post_repair_test: "Post-repair test",
};

const factorMeta = {
  cooking: {
    label: "Cooking exposure",
    categories: {
      oven_reheat: "Oven or reheat",
      open_flame: "Open flame",
      frying_wok_solid_fuel: "Frying, wok, or solid fuel",
    },
    points: { oven_reheat: 0, open_flame: 2, frying_wok_solid_fuel: 4 },
  },
  suppression: {
    label: "Suppression system",
    categories: {
      current: "Current",
      inapplicable: "Inapplicable",
      failed: "Failed",
    },
    points: { current: 0, inapplicable: 0, failed: 10 },
  },
  exhaust: {
    label: "Hood and exhaust",
    categories: {
      current: "Current",
      inapplicable: "Inapplicable",
      overdue_or_defective: "Overdue or defective",
    },
    points: { current: 0, inapplicable: 0, overdue_or_defective: 3 },
  },
  losses: {
    label: "Loss history",
    categories: {
      zero: "No losses",
      one: "One loss",
      two_or_more: "Two or more losses",
    },
    points: { zero: 0, one: 1, two_or_more: 3 },
  },
};

const samples = {
  B12: {
    date: "2026-11-11",
    text:
      "B12 — Juniper Oven Bakery, 12 Example Lane, Suite B.\n" +
      "We bake bread in two electric deck ovens. We do not fry. Each oven has a high-temperature cutoff.\n" +
      "Both temperature cutoffs passed a functional test on 2026-09-18. The contractor cleaned the oven hood and duct on 2026-10-05.\n" +
      "We report no fire losses from 2023-11-01 through 2026-10-31.",
  },
  F24: {
    date: "2026-11-11",
    text:
      "F24 — Copper Basket Takeaway, 24 Example Lane.\n" +
      "We use two deep fryers on active line F2. The wet-chemical system covers both fryers. Its discharge interlock failed the test on 2026-10-03.\n" +
      "The defect is still open and no repair has taken place. The 2026-10-15 invoice covers hood and duct cleaning only.\n" +
      "We report no fire losses for the three years ending 2026-10-31.",
  },
  D17: {
    date: "2026-11-11",
    text:
      "D17 — Maple Diner, 17 Example Lane. We grill and deep-fry on line F1.\n" +
      "F1 has wet-chemical protection. The 2026-11-01 inspection recorded a failed actuation test.\n" +
      "We replaced the actuator on 2026-11-10. Our hood and duct were cleaned on 2026-10-12.\n" +
      "We report no fire losses during the three years ending 2026-10-31.",
  },
};

let draft = null;
let question = null;
let currentFile = null;
let lastReview = null;
let busy = false;
let reviewing = false;
let typingBubble = null;
let reviewPolling = null;

function showStatus(id, text = "") {
  const element = find(id);
  element.textContent = text;
  element.hidden = !text;
}

function formatBytes(bytes) {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

function setStagePill(text) {
  find("stage-pill").textContent = text;
}

function updateStepper(state) {
  for (const stage of stages) {
    const step = document.querySelector(`[data-stage="${stage}"]`);
    const desc = document.querySelector(`[data-stage-status="${stage}"]`);
    const stageState = state[stage] ?? "idle";
    step.classList.remove("is-active", "is-running", "is-complete", "is-failed");
    if (stageState === "active") step.classList.add("is-active");
    if (stageState === "running") step.classList.add("is-active", "is-running");
    if (stageState === "complete") step.classList.add("is-complete");
    if (stageState === "failed") step.classList.add("is-failed");

    const indexEl = step.querySelector(".step-index");
    if (stageState === "complete") indexEl.textContent = "✓";
    else if (stageState === "failed") indexEl.textContent = "!";
    else indexEl.textContent = String(stages.indexOf(stage) + 1);

    desc.textContent = state.labels?.[stage] ?? defaultStageDescriptions[stage];
  }
}

function syncPipelineIdleState() {
  if (lastReview) {
    applyReviewStepper(lastReview);
    return;
  }
  const intakeReady = Boolean(draft && !question);
  if (intakeReady) {
    updateStepper({
      intake: "complete",
      enrichment: "active",
      risk_scoring: "idle",
      recommendation: "idle",
      labels: {
        intake: "Draft complete",
        enrichment: "Ready to run",
      },
    });
    setStagePill("Ready for review");
  } else {
    updateStepper({
      intake: "active",
      enrichment: "idle",
      risk_scoring: "idle",
      recommendation: "idle",
      labels: {
        intake: draft ? "Resolving details" : "Collecting claims",
      },
    });
    setStagePill("Intake");
  }
}

function applyReviewStepper(review) {
  if (review.failed_stage) {
    const failIdx = stages.indexOf(review.failed_stage);
    const state = { labels: {} };
    stages.forEach((stage, idx) => {
      if (idx < failIdx) {
        state[stage] = "complete";
        state.labels[stage] = "Completed";
      } else if (idx === failIdx) {
        state[stage] = "failed";
        state.labels[stage] = "Escalated";
      } else {
        state[stage] = "idle";
      }
    });
    updateStepper(state);
    setStagePill(`Escalated at ${stageLabels[review.failed_stage]}`);
    return;
  }

  const verdict = parseVerdict(review);
  updateStepper({
    intake: "complete",
    enrichment: "complete",
    risk_scoring: "complete",
    recommendation: "complete",
    labels: {
      intake: "Draft complete",
      enrichment: review.premises_id ? `Site ${review.premises_id}` : "Verified",
      risk_scoring: formatTotalsShort(review.assessment?.possible_totals),
      recommendation: verdict.label,
    },
  });
  setStagePill(`Decision: ${verdict.label}`);
}

const runningLabels = {
  enrichment: "Checking premises records…",
  risk_scoring: "Scoring against rubric R1…",
  recommendation: "Drafting and checking the memo…",
};
const reviewPollMs = 1500;
const reviewPollLimitMs = 10 * 60 * 1000;

function showReviewProgress(completedStages) {
  const done = new Set(completedStages);
  const active = stages.find((stage) => stage !== "intake" && !done.has(stage));
  const state = { intake: "complete", labels: { intake: "Draft complete" } };
  for (const stage of stages.slice(1)) {
    if (done.has(stage)) {
      state[stage] = "complete";
      state.labels[stage] = "Completed";
    } else if (stage === active) {
      state[stage] = "running";
      state.labels[stage] = runningLabels[stage];
    } else {
      state[stage] = "idle";
    }
  }
  updateStepper(state);
  const label = runningLabels[active] ?? "Finishing review…";
  setStagePill(label);
  find("decision-loading-subtitle").textContent = label;
}

async function pollReview(statusUrl) {
  const poll = { cancelled: false };
  reviewPolling = poll;
  const deadline = Date.now() + reviewPollLimitMs;
  while (!poll.cancelled) {
    const response = await fetch(statusUrl, { cache: "no-store" });
    const progress = await response.json();
    if (!response.ok) throw new Error(progress.error ?? "Review status is unavailable.");
    if (progress.review) return progress.review;
    showReviewProgress(progress.completed_stages);
    if (Date.now() > deadline) {
      throw new Error(`Review ${progress.case_id} is still running. Check back later.`);
    }
    await new Promise((resolve) => setTimeout(resolve, reviewPollMs));
  }
  return null;
}

function stopReviewPolling() {
  if (reviewPolling) reviewPolling.cancelled = true;
  reviewPolling = null;
}

function refreshControls() {
  const hasInput = Boolean(message.value.trim() || currentFile);
  send.disabled = busy || !hasInput;
  send.textContent = busy && !reviewing ? "Reading…" : "Send";
  message.readOnly = busy;
  reset.disabled = busy || (transcript.children.length === 1 && !hasInput && !lastReview);
  for (const button of exampleButtons) {
    button.disabled = busy || Boolean(draft);
  }
  attach.disabled = busy;
  remove.disabled = busy;
  reviewButton.disabled = busy;
  reviewDate.disabled = busy;
  reviewSpinner.hidden = !reviewing;
  reviewButtonLabel.textContent = reviewing
    ? "Running review…"
    : lastReview
      ? "Run review again"
      : "Run review";
  find("agent-dot").classList.toggle("is-busy", busy);
}

function displayFile(file) {
  currentFile = file;
  find("attachment-chip").hidden = !file;
  find("selected-filename").textContent = file?.name ?? "";
  find("selected-filesize").textContent = file ? formatBytes(file.size) : "";
  fileInput.value = "";
  refreshControls();
}

function chooseFile(files) {
  if (!files.length || busy) return;
  const file = files[0];
  const extension = file.name.toLowerCase().split(".").at(-1);
  const limit = extension === "txt" ? 64 * 1024 : 6 * 1024 * 1024;
  if (files.length > 1) {
    showStatus("error", "Attach one file per message.");
  } else if (!file.name.includes(".") || !acceptedExtensions.has(extension)) {
    showStatus("error", "Attach a PDF, PNG, JPG, WebP, or TXT file.");
  } else if (!file.size || file.size > limit) {
    showStatus("error", `Attach a nonempty file up to ${extension === "txt" ? "64 KB" : "6 MB"}.`);
  } else {
    showStatus("error");
    displayFile(file);
    return;
  }
  displayFile(null);
}

function encodeFile(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => {
      resolve({ name: file.name, base64: reader.result.split(",")[1] });
    };
    reader.onerror = () =>
      reject(new Error("The file could not be read. Reattach it and try again."));
    reader.readAsDataURL(file);
  });
}

function addTurn(author, text, filename) {
  const entry = document.createElement("article");
  entry.className = `turn ${author}`;
  const title = document.createElement("h2");
  title.className = "turn-author";
  title.textContent = author === "agent" ? "Intake agent" : "You";
  entry.append(title);

  if (text) {
    const body = document.createElement("p");
    body.textContent = text;
    entry.append(body);
  }
  if (filename) {
    const note = document.createElement("span");
    note.className = "file-note";
    note.textContent = `Attached ${filename}`;
    entry.append(note);
  }
  transcript.append(entry);
  transcript.scrollTop = transcript.scrollHeight;
}

function showTypingIndicator() {
  removeTypingIndicator();
  const entry = document.createElement("article");
  entry.className = "turn agent";
  const dots = document.createElement("div");
  dots.className = "typing-dots";
  dots.setAttribute("aria-label", "Intake agent is reading");
  dots.append(document.createElement("span"), document.createElement("span"), document.createElement("span"));
  entry.append(dots);
  typingBubble = entry;
  transcript.append(entry);
  transcript.scrollTop = transcript.scrollHeight;
}

function removeTypingIndicator() {
  if (typingBubble) {
    typingBubble.remove();
    typingBubble = null;
  }
}

function showField(field, claim, complete) {
  const label = (value) => (field === "repair" ? (repairLabels[value] ?? value) : value);
  const row = find(`${field}-row`);
  const value = find(`${field}-value`);
  value.textContent = claim?.value ? label(claim.value) : "Awaiting answer";
  value.classList.toggle("pending", !complete);
  if (row) {
    row.classList.toggle("is-answered", Boolean(complete));
    row.classList.toggle("is-conflict", Boolean(claim?.alternative));
  }
  const alternative = find(`${field}-conflict`);
  alternative.hidden = !claim?.alternative;
  alternative.textContent = claim?.alternative
    ? `Needs confirmation: ${label(claim.alternative)}`
    : "";
}

function renderPropertyDetails(details, repair) {
  const rows = [];
  let answered = 0;
  for (const [key, label] of Object.entries(propertyLabels)) {
    if (
      key === "post_repair_test" &&
      !details[key] &&
      (!repair || ["unknown", "not_repaired"].includes(repair))
    ) {
      continue;
    }
    const claim = details[key];
    const row = document.createElement("div");
    row.className = "field-row";
    const title = document.createElement("dt");
    const answer = document.createElement("dd");
    title.textContent = label;
    answer.textContent = claim?.value ?? "Awaiting answer";
    if (claim?.value && !claim.alternative) {
      answered++;
      row.classList.add("is-answered");
    } else {
      answer.className = "pending";
    }
    row.append(title, answer);
    if (claim?.alternative) {
      row.classList.add("is-conflict");
      const conflict = document.createElement("dd");
      conflict.className = "conflict";
      conflict.textContent = `Needs confirmation: ${claim.alternative}`;
      row.append(conflict);
    }
    rows.push(row);
  }
  find("property-fields").replaceChildren(...rows);
  return { answered, total: rows.length };
}

function renderDraft() {
  const nameComplete = Boolean(draft?.restaurant.value && !draft.restaurant.alternative);
  const repairComplete = Boolean(
    draft?.repair.value && draft.repair.value !== "date_needed" && !draft.repair.alternative
  );
  showField("restaurant", draft?.restaurant, nameComplete);
  showField("repair", draft?.repair, repairComplete);

  const incidents = draft?.incidents ?? [];
  const hasRepair = Boolean(draft?.repair.value);
  const showIncidents = incidents.length > 0;
  find("incident-value").textContent = incidents.join("\n") || "Awaiting answer";
  find("incident-row").hidden = !showIncidents;
  find("incident-row").classList.toggle("is-answered", showIncidents);
  find("repair-row").hidden = !hasRepair;

  const property = renderPropertyDetails(draft?.property_details ?? {}, draft?.repair.value);
  const total = 1 + property.total + Number(showIncidents) + Number(hasRepair);
  const answered =
    property.answered +
    Number(nameComplete) +
    Number(incidents.length > 0) +
    Number(repairComplete);

  find("progress-label").textContent = `${answered} of ${total} fields answered`;
  find("draft-progress").max = total;
  find("draft-progress").value = answered;
  renderPunches(answered, total);

  const ready = Boolean(draft && !question);
  const badge = find("readiness-badge");
  badge.textContent = lastReview ? "Reviewed" : ready ? "Ready" : "In progress";
  badge.classList.toggle("is-ready", ready || Boolean(lastReview));

  find("ledger-note").textContent = ready
    ? "Intake is complete. Choose the date to check records against, then run the review."
    : "Answer the intake questions to unlock the review.";

  download.hidden = !ready;
  find("review-controls").hidden = !ready;
  syncPipelineIdleState();
}

function renderPunches(answered, total) {
  const punches = find("punches");
  const previous = punches.querySelectorAll(".is-punched").length;
  const slots = Array.from({ length: total }, (_, index) => {
    const slot = document.createElement("span");
    slot.className = "punch";
    if (index < answered) slot.classList.add("is-punched");
    if (index < previous) slot.style.animation = "none";
    return slot;
  });
  punches.replaceChildren(...slots);
}

function noteDocument(filename) {
  const item = document.createElement("li");
  item.textContent = filename;
  find("document-list").append(item);
  find("sources").hidden = false;
}

/* Decision & Rubric Rendering */
function parseVerdict(review) {
  if (review.failed_stage) {
    return {
      kind: "escalate",
      label: "Escalated",
      title: `Escalated at ${stageLabels[review.failed_stage] ?? review.failed_stage}`,
      headline: review.escalation ?? "This case needs an underwriter to review it by hand.",
    };
  }
  const memo = (review.memo ?? "").trim();
  const firstLine = (memo.split(/\r?\n/, 1)[0] ?? "").replace(/^[#\s]+/, "").replaceAll("**", "").trim();
  const match = firstLine.match(/^(APPROVE|DENY|REFER)\b[:\s—–-]*(.*)$/i);
  if (match) {
    const code = match[1].toUpperCase();
    const rest = match[2].trim();
    const map = {
      APPROVE: { kind: "approve", label: "Approve", title: "Recommended for coverage" },
      DENY: { kind: "deny", label: "Decline", title: "Recommended to decline" },
      REFER: { kind: "refer", label: "Refer", title: "Referred before a final decision" },
    };
    return {
      ...map[code],
      headline: rest ? rest.charAt(0).toUpperCase() + rest.slice(1) : firstLine,
    };
  }
  return {
    kind: "refer",
    label: "Reviewed",
    title: "Underwriting recommendation",
    headline: firstLine || "See the underwriting memo below.",
  };
}

function formatTotalsShort(totals) {
  if (!totals || !totals.length) return "Scored";
  if (totals.length === 1) return `${totals[0]} pts`;
  return `${Math.min(...totals)}–${Math.max(...totals)} pts`;
}

function formatPointsRange(points) {
  if (!points || !points.length) return "0 pts";
  const min = Math.min(...points);
  const max = Math.max(...points);
  if (min === max) return min === 0 ? "0 pts" : `+${min} pts`;
  return `+${min}–${max} pts`;
}

function pointsSeverity(points) {
  if (!points || !points.length) return "low";
  const max = Math.max(...points);
  if (max >= 10) return "high";
  if (max > 0) return "medium";
  return "low";
}

function appendInlineFormatted(parent, text) {
  const parts = text.split(/(\*\*[^*]+\*\*)/g);
  for (const part of parts) {
    if (!part) continue;
    if (part.startsWith("**") && part.endsWith("**") && part.length > 4) {
      const strong = document.createElement("strong");
      strong.textContent = part.slice(2, -2);
      parent.append(strong);
    } else {
      parent.append(document.createTextNode(part));
    }
  }
}

function renderMemo(memoText) {
  const container = find("memo-body");
  container.replaceChildren();
  if (!memoText || !memoText.trim()) {
    const empty = document.createElement("p");
    empty.className = "memo-empty";
    empty.textContent = "No underwriting memo was produced because the case escalated before recommendation completion.";
    container.append(empty);
    return;
  }

  const lines = memoText.trim().split(/\r?\n/);
  let currentList = null;

  for (const rawLine of lines) {
    const line = rawLine.trim();
    if (!line) {
      currentList = null;
      continue;
    }
    const bulletMatch = line.match(/^[-*•]\s+(.*)$/);
    if (bulletMatch) {
      if (!currentList) {
        currentList = document.createElement("ul");
        container.append(currentList);
      }
      const li = document.createElement("li");
      appendInlineFormatted(li, bulletMatch[1]);
      currentList.append(li);
    } else {
      currentList = null;
      const p = document.createElement("p");
      appendInlineFormatted(p, line);
      container.append(p);
    }
  }
}

function renderAssessment(assessment) {
  const rubricPane = find("rubric-pane");
  const decisionGrid = document.querySelector(".decision-grid");
  const scorePanel = find("score-panel");

  if (!assessment) {
    rubricPane.hidden = true;
    scorePanel.hidden = true;
    decisionGrid.classList.add("is-single");
    return;
  }

  rubricPane.hidden = false;
  scorePanel.hidden = false;
  decisionGrid.classList.remove("is-single");

  const totals = assessment.possible_totals ?? [];
  const minTotal = totals.length ? Math.min(...totals) : 0;
  const maxTotal = totals.length ? Math.max(...totals) : 0;
  find("score-value").textContent =
    minTotal === maxTotal ? `${minTotal} points` : `${minTotal}–${maxTotal} points`;
  const meter = find("score-meter");
  meter.style.setProperty("--min", String(Math.min(minTotal, 20)));
  meter.style.setProperty("--max", String(Math.min(maxTotal, 20)));

  const capEl = find("score-cap");
  capEl.classList.remove("within-cap", "above-cap");
  if (maxTotal <= 6) {
    capEl.textContent = "Within the policy cap of 6";
    capEl.classList.add("within-cap");
  } else if (minTotal > 6) {
    capEl.textContent = "Over the policy cap of 6";
    capEl.classList.add("above-cap");
  } else {
    capEl.textContent = "Could fall either side of the cap of 6";
  }

  const scenarios = assessment.findings?.scenarios ?? [];
  const scenarioCount = find("scenario-count");
  if (scenarios.length > 1) {
    scenarioCount.textContent = `${scenarios.length} scenarios`;
    scenarioCount.hidden = false;
  } else {
    scenarioCount.hidden = true;
  }

  const grid = find("factors-grid");
  const cards = [];

  for (const key of ["cooking", "suppression", "exhaust", "losses"]) {
    const meta = factorMeta[key];
    const finding = assessment.findings?.[key];
    if (!finding) continue;

    const pts = assessment.possible_points?.[key] ?? [];
    const severity = pointsSeverity(pts);
    const categories = [...new Set(scenarios.map((s) => s[key]).filter(Boolean))];

    const card = document.createElement("div");
    card.className = `factor-card${severity === "high" ? " is-high" : severity === "medium" ? " is-medium" : ""}`;

    const top = document.createElement("div");
    top.className = "factor-top";

    const titleGroup = document.createElement("div");
    titleGroup.className = "factor-title-group";
    const nameEl = document.createElement("span");
    nameEl.className = "factor-name";
    nameEl.textContent = meta.label;
    titleGroup.append(nameEl);

    for (const cat of categories) {
      const catEl = document.createElement("span");
      catEl.className = "factor-category";
      catEl.textContent = meta.categories[cat] ?? cat;
      titleGroup.append(catEl);
    }

    const pill = document.createElement("span");
    pill.className = `points-pill${severity === "high" ? " is-high" : severity === "medium" ? " is-medium" : ""}`;
    pill.textContent = formatPointsRange(pts);

    top.append(titleGroup, pill);
    card.append(top);

    const reasonEl = document.createElement("p");
    reasonEl.className = "factor-reason";
    reasonEl.textContent = finding.reason;
    card.append(reasonEl);

    if (finding.evidence_ids?.length) {
      const evRow = document.createElement("div");
      evRow.className = "evidence-list";
      const evLabel = document.createElement("span");
      evLabel.className = "evidence-label";
      evLabel.textContent = "Evidence:";
      evRow.append(evLabel);
      for (const id of finding.evidence_ids) {
        const tag = document.createElement("span");
        tag.className = "evidence-tag";
        tag.textContent = id;
        evRow.append(tag);
      }
      card.append(evRow);
    }

    if (finding.missing_evidence) {
      const missing = document.createElement("div");
      missing.className = "missing-evidence";
      const strong = document.createElement("strong");
      strong.textContent = "Missing evidence: ";
      missing.append(strong, document.createTextNode(finding.missing_evidence));
      card.append(missing);
    }

    cards.push(card);
  }
  grid.replaceChildren(...cards);

  const scenariosBox = find("scenarios-box");
  if (scenarios.length > 1) {
    const rows = scenarios.map((scenario, index) => {
      const total =
        (factorMeta.cooking.points[scenario.cooking] ?? 0) +
        (factorMeta.suppression.points[scenario.suppression] ?? 0) +
        (factorMeta.exhaust.points[scenario.exhaust] ?? 0) +
        (factorMeta.losses.points[scenario.losses] ?? 0);
      const row = document.createElement("div");
      row.className = "scenario-row";
      const desc = document.createElement("span");
      desc.textContent = [
        factorMeta.cooking.categories[scenario.cooking] ?? scenario.cooking,
        `suppression ${(factorMeta.suppression.categories[scenario.suppression] ?? scenario.suppression).toLowerCase()}`,
        `exhaust ${(factorMeta.exhaust.categories[scenario.exhaust] ?? scenario.exhaust).toLowerCase()}`,
        (factorMeta.losses.categories[scenario.losses] ?? scenario.losses).toLowerCase(),
      ].join(", ");
      const score = document.createElement("strong");
      score.textContent = `${total} pts`;
      row.append(desc, score);
      return row;
    });
    find("scenarios-list").replaceChildren(...rows);
    scenariosBox.hidden = false;
  } else {
    scenariosBox.hidden = true;
  }
}

function renderReview(review) {
  lastReview = review;
  const section = find("decision-section");
  const loading = find("decision-loading");
  const card = find("decision-card");
  section.hidden = false;
  loading.hidden = true;
  card.hidden = false;

  const verdict = parseVerdict(review);
  const banner = find("decision-banner");
  banner.className = `decision-banner verdict-${verdict.kind}`;
  find("verdict-badge").textContent = verdict.label;
  find("decision-heading").textContent = verdict.title;
  find("decision-headline").textContent = verdict.headline;

  const premisesPill = find("meta-premises");
  if (review.premises_id) {
    premisesPill.textContent = `Premises ${review.premises_id}`;
    premisesPill.hidden = false;
  } else {
    premisesPill.hidden = true;
  }
  find("meta-date").textContent = `As of ${review.as_of}`;
  const casePill = find("meta-case");
  casePill.textContent = `Case ${String(review.case_id).slice(0, 8)}`;
  casePill.title = review.case_id;

  const escalationBanner = find("escalation-banner");
  if (review.failed_stage || review.escalation) {
    escalationBanner.hidden = false;
    find("escalation-title").textContent = review.failed_stage
      ? `Stopped at ${stageLabels[review.failed_stage] ?? review.failed_stage}, needs an underwriter`
      : "Needs an underwriter";
    find("escalation-body").textContent = review.escalation ?? "";
  } else {
    escalationBanner.hidden = true;
  }

  renderMemo(review.memo);
  renderAssessment(review.assessment);
  renderDraft();
  applyReviewStepper(review);
  section.scrollIntoView({ behavior: "smooth", block: "start" });
}

function clearReviewDisplay() {
  lastReview = null;
  find("decision-section").hidden = true;
  find("decision-loading").hidden = true;
  find("decision-card").hidden = true;
}

/* Events */
form.addEventListener("submit", async (event) => {
  event.preventDefault();
  const text = message.value.trim();
  const file = currentFile;
  if (busy || (!text && !file)) return;
  busy = true;
  refreshControls();
  showStatus("error");
  showStatus("form-status", file ? "Reading your attachment…" : "Reading your message…");
  addTurn("applicant", text, file?.name);
  showTypingIndicator();
  let submitted = false;
  try {
    const attachment = file ? await encodeFile(file) : null;
    const response = await fetch("/api/intake", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ draft, question, message: text, attachment }),
    });
    const result = await response.json();
    if (!response.ok) throw new Error(result.error ?? "Intake is unavailable. Try again.");
    removeTypingIndicator();
    if (result.scope_notice) {
      addTurn("agent", result.scope_notice);
    } else {
      draft = result.draft;
      question = result.question;
      clearReviewDisplay();
      addTurn(
        "agent",
        result.question?.text ??
          "That covers everything. Check the draft on the right, choose a records date, and run the review."
      );
      if (file) noteDocument(file.name);
      renderDraft();
      message.placeholder = question ? "Type your reply…" : "Add or correct a detail…";
    }
    message.value = "";
    displayFile(null);
    submitted = true;
  } catch (error) {
    removeTypingIndicator();
    // Remove the optimistic applicant bubble if the request failed
    if (transcript.lastElementChild?.classList.contains("applicant")) {
      transcript.lastElementChild.remove();
    }
    showStatus(
      "error",
      error instanceof TypeError ? "Could not reach intake. Try again." : error.message
    );
  } finally {
    busy = false;
    refreshControls();
    showStatus("form-status");
    if (!submitted || download.hidden) message.focus();
    else reviewButton.focus();
  }
});

message.addEventListener("input", refreshControls);
message.addEventListener("keydown", (event) => {
  if ((event.metaKey || event.ctrlKey) && event.key === "Enter" && !send.disabled) {
    event.preventDefault();
    form.requestSubmit();
  }
});

attach.addEventListener("click", () => fileInput.click());
fileInput.addEventListener("change", () => chooseFile(fileInput.files));
remove.addEventListener("click", () => {
  displayFile(null);
  showStatus("error");
  attach.focus();
});

for (const button of exampleButtons) {
  button.addEventListener("click", () => {
    const sample = samples[button.dataset.example];
    if (!sample) return;
    message.value = sample.text;
    if (sample.date) reviewDate.value = sample.date;
    refreshControls();
    message.focus();
  });
}

reset.addEventListener("click", () => {
  draft = null;
  question = null;
  clearReviewDisplay();
  stopReviewPolling();
  transcript.replaceChildren(introduction.cloneNode(true));
  find("document-list").replaceChildren();
  find("sources").hidden = true;
  message.value = "";
  message.placeholder =
    "Premises, cooking equipment, fire controls, inspections, loss history…";
  showStatus("error");
  displayFile(null);
  renderDraft();
  message.focus();
});

const today = new Date();
today.setMinutes(today.getMinutes() - today.getTimezoneOffset());
reviewDate.value = today.toISOString().slice(0, 10);

reviewButton.addEventListener("click", async () => {
  if (busy || !draft || question || !reviewDate.reportValidity()) return;
  busy = true;
  reviewing = true;
  refreshControls();
  showStatus("error");

  const section = find("decision-section");
  section.hidden = false;
  find("decision-loading").hidden = false;
  find("decision-card").hidden = true;
  section.scrollIntoView({ behavior: "smooth", block: "nearest" });
  showReviewProgress([]);

  try {
    const response = await fetch("/api/review", {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "Idempotency-Key": crypto.randomUUID(),
      },
      body: JSON.stringify({ draft, as_of: reviewDate.value }),
    });
    const receipt = await response.json();
    if (!response.ok) throw new Error(receipt.error ?? "Review is unavailable.");
    const review = await pollReview(receipt.status_url);
    stopReviewPolling();
    if (review) renderReview(review);
  } catch (error) {
    stopReviewPolling();
    find("decision-loading").hidden = true;
    if (lastReview) {
      find("decision-card").hidden = false;
    } else {
      section.hidden = true;
    }
    showStatus("error", error instanceof TypeError ? "Could not reach review endpoint." : error.message);
    syncPipelineIdleState();
  } finally {
    busy = false;
    reviewing = false;
    refreshControls();
  }
});

function downloadJson(filename, data) {
  const blob = new Blob([JSON.stringify(data, null, 2) + "\n"], { type: "application/json" });
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

download.addEventListener("click", () => {
  if (!draft || download.hidden) return;
  const repair = draft.repair.value;
  const reportedRepair = repair in repairLabels ? null : repair;
  const application = {
    restaurant: draft.restaurant.value,
    incidents: draft.incidents,
    property_details: Object.fromEntries(
      Object.entries(draft.property_details).map(([key, claim]) => [key, claim.value])
    ),
  };
  if (repair) {
    application.repair_status = reportedRepair ? "reported" : repair;
    application.reported_repair = reportedRepair;
  }
  downloadJson("intake-draft.json", application);
});

find("download-review").addEventListener("click", () => {
  if (!lastReview) return;
  const suffix = lastReview.premises_id ? `-${lastReview.premises_id.toLowerCase()}` : "";
  downloadJson(`underwriting-decision${suffix}.json`, lastReview);
});

find("copy-memo").addEventListener("click", async () => {
  if (!lastReview) return;
  const button = find("copy-memo");
  const text = lastReview.memo || lastReview.escalation || "";
  if (!text) return;
  try {
    await navigator.clipboard.writeText(text);
    button.textContent = "Copied";
    setTimeout(() => {
      button.textContent = "Copy memo";
    }, 1800);
  } catch {
    showStatus("error", "Clipboard access is unavailable in this browser.");
  }
});

composer.addEventListener("dragover", (event) => {
  if (!event.dataTransfer.types.includes("Files")) return;
  event.preventDefault();
  if (!busy) composer.classList.add("dragging");
});
composer.addEventListener("dragleave", (event) => {
  if (!composer.contains(event.relatedTarget)) composer.classList.remove("dragging");
});
composer.addEventListener("drop", (event) => {
  if (!event.dataTransfer.types.includes("Files")) return;
  event.preventDefault();
  composer.classList.remove("dragging");
  chooseFile(event.dataTransfer.files);
});

renderDraft();
