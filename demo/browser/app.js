const $ = id => document.getElementById(id);
const controls = ["run", "source", "mode", "strategy", "sample", "clear"];
const example = "문의 담당자는 라미소입니다.\n연락처: 010-2345-6789\n이메일: demo@example.com\n주소: 강원도 강릉시 주문진읍 주문북로 21";
let worker, ready = false, busy = false, request = 0, last = null, timeout;

function lock(value) {
  busy = value;
  for (const id of controls) $(id).disabled = busy || (id === "run" && !ready);
  $("strategy").disabled = busy || $("mode").value === "AUDIT";
}
function resetResult() {
  last = null;
  $("output").value = "";
  $("copy").disabled = true;
  $("reviewed").checked = false;
  $("review").hidden = true;
  $("warning").textContent = "탐지한 항목만 집계합니다. 놓친 개인정보가 남을 수 있습니다. / Counts exclude missed values.";
  const audit = $("mode").value === "AUDIT";
  $("strategy").disabled = busy || audit;
  $("run").textContent = audit ? "탐지만 실행 / Inspect" : "탐지 및 마스킹 / Run";
  for (const id of ["found", "blocked", "remaining"]) $(id).textContent = "0";
  $("labels").replaceChildren();
  $("spans").replaceChildren();
  $("feedback").value = "";
  $("feedback").hidden = true;
}
function failed(message) {
  clearTimeout(timeout);
  worker?.terminate();
  ready = false;
  resetResult();
  lock(false);
  $("status").textContent = message;
  $("reload").hidden = false;
}
function start() {
  $("reload").hidden = true;
  $("status").textContent = "로컬 엔진 준비 중 / Loading local engine";
  worker = new Worker("./worker.js", { type: "module" });
  timeout = setTimeout(() => failed("엔진 로드 시간 초과 / Engine setup timed out"), 120000);
  worker.onerror = () => failed("로컬 엔진 실패 / Local engine failed");
  worker.onmessage = ({ data }) => {
    if ("ready" in data) {
      clearTimeout(timeout);
      if (!data.ready) return failed("엔진을 불러오지 못했습니다 / Reload to retry");
      ready = true;
      $("version").textContent = data.version;
      $("status").textContent = "브라우저 로컬 실행 준비 완료 / Engine ready";
      lock(false);
      return;
    }
    if (data.id !== request) return;
    clearTimeout(timeout);
    lock(false);
    if (data.result.error) {
      resetResult();
      $("warning").textContent = "처리가 실패했습니다. 원문을 내보내지 않았습니다. / Processing failed.";
      return;
    }
    const result = data.result;
    last = { version: result.version, mode: $("mode").value, strategy: $("strategy").value };
    $("output").value = result.text;
    const audit = last.mode === "AUDIT";
    const partial = last.strategy === "partial";
    const remaining = result.spans.length - (result.actions.BLOCK || 0);
    const needsReview = remaining > 0 || partial || !result.spans.length;
    $("review").hidden = audit || !needsReview || !result.text;
    $("copy").disabled = audit || needsReview || !result.text;
    $("found").textContent = String(result.spans.length);
    $("blocked").textContent = String(result.actions.BLOCK || 0);
    $("remaining").textContent = String(remaining);
    for (const [label, count] of Object.entries(result.labels)) {
      const tag = document.createElement("span");
      tag.textContent = label + " " + count;
      $("labels").append(tag);
    }
    for (const span of result.spans) {
      const li = document.createElement("li");
      li.textContent = span.label + " · " + span.action + " · " + span.start + ":" + span.end;
      $("spans").append(li);
    }
    const notices = [];
    if (audit) {
      notices.push("검사 전용입니다. 결과는 원문과 같아 복사 버튼을 비활성화했습니다. / Inspect only. No masking.");
    } else if (!result.spans.length) {
      notices.push("탐지된 항목이 없어 원문이 그대로 표시됩니다. / No matches. Original text shown.");
    } else {
      if (remaining) notices.push("원문 유지 / Kept: REVIEW " + (result.actions.REVIEW || 0) +
        ", ALLOW " + (result.actions.ALLOW || 0) + ".");
      if (partial) notices.push("부분 마스킹으로 일부 값이 보입니다. / Partial values may be visible.");
    }
    notices.push("놓친 개인정보가 남을 수 있습니다. 공유 전 검토하세요. / Review before sharing.");
    $("warning").textContent = notices.join(" ");
  };
}
$("sample").onclick = () => { resetResult(); $("source").value = example; };
$("clear").onclick = () => { resetResult(); $("source").value = ""; };
for (const id of ["source", "mode", "strategy"]) $(id).addEventListener("input", resetResult);
$("reload").onclick = start;
$("run").onclick = () => {
  if (!ready || busy) return;
  resetResult();
  const text = $("source").value;
  if (text.length > 65536 || Array.from(text).length > 32768) {
    $("warning").textContent = "32,768자 이하로 입력하세요. / Input too long.";
    return;
  }
  lock(true);
  $("warning").textContent = "처리 중 / Processing";
  timeout = setTimeout(() => failed("처리 시간 초과 / Processing timed out"), 45000);
  worker.postMessage({ id: ++request, payload: { text, mode: $("mode").value, strategy: $("strategy").value } });
};
$("reviewed").onchange = () => {
  if (last && !$("review").hidden) $("copy").disabled = !$("reviewed").checked;
};
$("copy").onclick = async () => {
  if (!last || $("copy").disabled) return;
  try { await navigator.clipboard.writeText($("output").value); }
  catch { $("output").focus(); $("output").select(); }
};
$("draft").onclick = () => {
  const settings = last || { version: $("version").textContent, mode: $("mode").value, strategy: $("strategy").value };
  $("feedback").value = "ko-pii version: " + settings.version + "\nMode: " + settings.mode +
    "\nStrategy: " + settings.strategy + "\nEnvironment: local browser demo\n\n" +
    "Synthetic input (no real PII):\n\nExpected result:\n\nActual result (synthetic only):\n";
  $("feedback").hidden = false;
  $("feedback").focus();
  $("feedback").select();
};
resetResult();
start();
