const find = (id) => document.getElementById(id);
const form = find("intake-form");
const message = find("message");
const fileInput = find("attachment");
const composer = form.querySelector(".composer");
const transcript = find("transcript");
const introduction = transcript.firstElementChild.cloneNode(true);
const send = find("send");
const example = find("example");
const reset = find("reset");
const attach = find("attach-button");
const remove = find("remove-file");
const download = find("download");
const acceptedExtensions = new Set(["pdf", "png", "jpg", "jpeg", "webp", "txt"]);
const repairLabels = {
  date_needed: "Repair reported, date needed",
  not_repaired: "No repair reported",
  unknown: "Applicant is unsure",
};

let draft = null;
let question = null;
let currentFile = null;
let busy = false;

function showStatus(id, text = "") {
  const element = find(id);
  element.textContent = text;
  element.hidden = !text;
}

function refreshControls() {
  const hasInput = Boolean(message.value.trim() || currentFile);
  send.disabled = busy || !hasInput;
  send.textContent = busy ? "Reading…" : "Send";
  message.readOnly = busy;
  reset.disabled = busy || (transcript.children.length === 1 && !hasInput);
  example.disabled = busy || Boolean(draft);
  attach.disabled = busy;
  remove.disabled = busy;
  find("review").disabled = busy;
  find("review-date").disabled = busy;
}

function displayFile(file) {
  currentFile = file;
  find("attachment-chip").hidden = !file;
  find("selected-filename").textContent = file?.name ?? "";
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
    reader.onerror = () => reject(new Error("The file could not be read. Reattach it and try again."));
    reader.readAsDataURL(file);
  });
}

function addTurn(author, text, filename) {
  const entry = document.createElement("article");
  entry.className = `turn ${author}`;
  const avatar = document.createElement("div");
  avatar.className = "avatar";
  avatar.setAttribute("aria-hidden", "true");
  avatar.textContent = author === "agent" ? "I" : "Y";
  const bubble = document.createElement("div");
  bubble.className = "message";
  const title = document.createElement("h3");
  title.textContent = author === "agent" ? "Intake agent" : "You";
  bubble.append(title);
  if (text) {
    const body = document.createElement("p");
    body.textContent = text;
    bubble.append(body);
  }
  if (filename) {
    const note = document.createElement("p");
    note.className = "file-note";
    note.textContent = `Attachment · ${filename}`;
    bubble.append(note);
  }
  entry.append(avatar, bubble);
  transcript.append(entry);
  transcript.scrollTop = transcript.scrollHeight;
}

function showField(field, claim, complete) {
  const label = (value) => field === "repair" ? (repairLabels[value] ?? value) : value;
  const value = find(`${field}-value`);
  value.textContent = claim?.value ? label(claim.value) : "Awaiting answer";
  value.classList.toggle("pending", !complete);
  const alternative = find(`${field}-conflict`);
  alternative.hidden = !claim?.alternative;
  alternative.textContent = claim?.alternative
    ? `Needs confirmation · ${label(claim.alternative)}`
    : "";
}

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

function renderPropertyDetails(details, repair) {
  const rows = [];
  let answered = 0;
  for (const [key, label] of Object.entries(propertyLabels)) {
    if (key === "post_repair_test" && !details[key] && (!repair || ["unknown", "not_repaired"].includes(repair))) continue;
    const claim = details[key];
    const row = document.createElement("div");
    const title = document.createElement("dt");
    const answer = document.createElement("dd");
    title.textContent = label;
    answer.textContent = claim?.value ?? "Awaiting answer";
    if (claim?.value && !claim.alternative) answered++;
    else answer.className = "pending";
    row.append(title, answer);
    if (claim?.alternative) {
      const conflict = document.createElement("dd");
      conflict.className = "conflict";
      conflict.textContent = `Needs confirmation · ${claim.alternative}`;
      row.append(conflict);
    }
    rows.push(row);
  }
  find("property-fields").replaceChildren(...rows);
  return {answered, total: rows.length};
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
  find("repair-row").hidden = !hasRepair;
  const property = renderPropertyDetails(draft?.property_details ?? {}, draft?.repair.value);
  const total = 1 + property.total + Number(showIncidents) + Number(hasRepair);
  const answered = property.answered + Number(nameComplete) + Number(incidents.length > 0) + Number(repairComplete);
  find("progress-label").textContent = `${answered} of ${total} fields answered`;
  find("draft-progress").max = total;
  find("draft-progress").value = answered;
  download.hidden = !draft || Boolean(question);
  find("review-controls").hidden = download.hidden;
  showStatus("review-result");
}

function noteDocument(filename) {
  const item = document.createElement("li");
  item.textContent = filename;
  find("document-list").append(item);
  find("sources").hidden = false;
}

form.addEventListener("submit", async (event) => {
  event.preventDefault();
  const text = message.value.trim();
  const file = currentFile;
  if (busy || (!text && !file)) return;
  busy = true;
  refreshControls();
  showStatus("error");
  showStatus("form-status", file ? "Reading your attachment…" : "Reading your message…");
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
    addTurn("applicant", text, file?.name);
    if (result.scope_notice) {
      addTurn("agent", result.scope_notice);
    } else {
      draft = result.draft;
      question = result.question;
      addTurn("agent", result.question?.text ?? "Your draft is ready. Review the details and choose a review date to submit it.");
      if (file) noteDocument(file.name);
      renderDraft();
      message.placeholder = question ? "Type your reply…" : "Add or correct a detail…";
    }
    message.value = "";
    displayFile(null);
    submitted = true;
  } catch (error) {
    showStatus("error", error instanceof TypeError ? "Could not reach intake. Try again." : error.message);
  } finally {
    busy = false;
    refreshControls();
    showStatus("form-status");
    if (!submitted || download.hidden) message.focus();
    else download.focus();
  }
});

message.addEventListener("input", refreshControls);
attach.addEventListener("click", () => fileInput.click());
fileInput.addEventListener("change", () => chooseFile(fileInput.files));
remove.addEventListener("click", () => {
  displayFile(null);
  showStatus("error");
  attach.focus();
});
example.addEventListener("click", () => {
  message.value = "I own Maple Diner. We had our fryer suppression system repaired.";
  refreshControls();
  message.focus();
});
reset.addEventListener("click", () => {
  draft = null;
  question = null;
  transcript.replaceChildren(introduction.cloneNode(true));
  find("document-list").replaceChildren();
  find("sources").hidden = true;
  message.value = "";
  message.placeholder = "Type your application details…";
  showStatus("error");
  displayFile(null);
  renderDraft();
  message.focus();
});
const reviewDate = find("review-date");
const today = new Date();
today.setMinutes(today.getMinutes() - today.getTimezoneOffset());
reviewDate.value = today.toISOString().slice(0, 10);
reviewDate.addEventListener("change", () => showStatus("review-result"));
find("review").addEventListener("click", async () => {
  if (busy || !draft || question || !reviewDate.reportValidity()) return;
  busy = true;
  refreshControls();
  showStatus("error");
  showStatus("review-result", "Reviewing evidence and preparing a recommendation…");
  try {
    const response = await fetch("/api/review", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ draft, as_of: reviewDate.value }),
    });
    const result = await response.json();
    if (!response.ok) throw new Error(result.error ?? "Review is unavailable.");
    const outcome = result.failed_stage
      ? `Human review required at ${result.failed_stage}. ${result.escalation}`
      : result.memo;
    showStatus("review-result", `Case ${result.case_id} · ${result.as_of}\n${outcome}`);
  } catch (error) {
    showStatus("review-result");
    showStatus("error", error.message);
  } finally {
    busy = false;
    refreshControls();
  }
});
download.addEventListener("click", () => {
  if (!draft || download.hidden) return;
  const repair = draft.repair.value;
  const reportedRepair = repair in repairLabels ? null : repair;
  const application = {
    restaurant: draft.restaurant.value,
    incidents: draft.incidents,
    property_details: Object.fromEntries(Object.entries(draft.property_details).map(([key, claim]) => [key, claim.value])),
  };
  if (repair) {
    application.repair_status = reportedRepair ? "reported" : repair;
    application.reported_repair = reportedRepair;
  }
  const blob = new Blob([JSON.stringify(application, null, 2) + "\n"], { type: "application/json" });
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = "intake-draft.json";
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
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
