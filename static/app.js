const form = document.querySelector("#task-form");
const submit = form.querySelector('button[type="submit"]');
const formError = document.querySelector("#form-error");
const listError = document.querySelector("#list-error");
const taskDetail = document.querySelector("#task-detail");
const taskList = document.querySelector("#task-list");
const fields = form.elements;
const operations = {
  text_stats: "Статистика текста",
  word_search: "Поиск слова",
  sha256: "Контрольная сумма SHA-256",
};
const statuses = {
  queued: "В очереди", running: "Выполняется", succeeded: "Выполнена",
  expired: "Просрочена", failed: "Ошибка",
};
const priorities = {low: "Низкий", normal: "Обычный", high: "Высокий"};
const outcomes = {
  succeeded: "Завершена", lease_expired: "Истёк срок обработки",
  deadline: "Истёк дедлайн", error: "Ошибка обработки",
};
let selectedId = null;
let lastList = "";
let lastDetail = "";
let refreshing = false;

function setError(element, message = "") {
  element.textContent = message;
  element.hidden = !message;
}

function toggleSearch() {
  const enabled = fields.operation.value === "word_search";
  document.querySelector("#search-field").hidden = !enabled;
  fields.search_word.disabled = !enabled;
  fields.search_word.required = enabled;
}

function suggestDeadline() {
  const date = new Date(Date.now() + 5 * 60_000);
  const local = new Date(date.getTime() - date.getTimezoneOffset() * 60_000);
  fields.deadline_at.value = local.toISOString().slice(0, 16);
}

async function request(path, options) {
  const response = await fetch(path, options);
  if (response.ok) return response.json();
  const body = await response.json().catch(() => ({}));
  const detail = body.detail;
  const friendly = {
    input_text: "Проверьте исходный текст.",
    search_word: "Укажите одно слово для поиска.",
    deadline_at: "Укажите корректный дедлайн в будущем.",
  };
  const message = Array.isArray(detail)
    ? detail.map(error => friendly[error.loc.at(-1)] || error.msg).join(" ")
    : detail;
  throw new Error(message || `Ошибка запроса (${response.status})`);
}

function showDetail(task) {
  const snapshot = JSON.stringify(task);
  if (snapshot === lastDetail) return;
  lastDetail = snapshot;
  const lines = [
    `№${task.id} · ${operations[task.operation]}`,
    `Статус: ${statuses[task.status]}`,
    `Приоритет: ${priorities[task.priority]}`,
    `Дедлайн: ${new Date(task.deadline_at).toLocaleString("ru-RU")}`,
    `Попыток: ${task.attempt_count}`,
  ];
  if (task.failure_reason) lines.push(task.failure_reason);
  if (task.result && task.operation === "text_stats") {
    lines.push(`Символов: ${task.result.characters}`, `Слов: ${task.result.words}`, `Строк: ${task.result.lines}`);
  }
  if (task.result && task.operation === "word_search") {
    lines.push(`Совпадений: ${task.result.occurrences}`);
    const numbers = task.result.line_numbers;
    if (numbers.length) lines.push(`Строки: ${numbers.join(", ")}`);
  }
  if (task.result && task.operation === "sha256") lines.push(`SHA-256: ${task.result.sha256}`);
  for (const attempt of task.attempts) {
    lines.push(`Попытка №${attempt.attempt_no} · ${attempt.worker_id} · ${outcomes[attempt.outcome] || "Выполняется"}`);
  }
  taskDetail.replaceChildren(...lines.map(line => {
    const paragraph = document.createElement("p");
    paragraph.textContent = line;
    return paragraph;
  }));
}

function showList(items) {
  const snapshot = JSON.stringify([selectedId, items.map(({id, operation, status}) => [id, operation, status])]);
  if (snapshot === lastList) return;
  lastList = snapshot;
  const focusedId = taskList.contains(document.activeElement) ? document.activeElement.dataset.id : null;
  taskList.replaceChildren(...items.map(task => {
    const item = document.createElement("li");
    const button = document.createElement("button");
    button.type = "button";
    button.dataset.id = task.id;
    button.textContent = `№${task.id} · ${operations[task.operation]} · ${statuses[task.status]}`;
    if (task.id === selectedId) button.setAttribute("aria-current", "true");
    button.addEventListener("click", () => {
      selectedId = task.id;
      showList(items);
      refresh();
    });
    item.append(button);
    return item;
  }));
  if (!items.length) {
    const item = document.createElement("li");
    item.textContent = "Задач пока нет.";
    taskList.append(item);
  }
  if (focusedId) taskList.querySelector(`[data-id="${focusedId}"]`)?.focus();
}

async function refresh() {
  if (refreshing) return;
  refreshing = true;
  try {
    const {items} = await request("/api/tasks");
    showList(items);
    if (selectedId !== null) {
      const id = selectedId;
      const task = await request(`/api/tasks/${id}`);
      if (selectedId === id) showDetail(task);
    }
    setError(listError);
  } catch (error) {
    setError(listError, error.message);
  } finally {
    refreshing = false;
  }
}

form.addEventListener("submit", async event => {
  event.preventDefault();
  submit.disabled = true;
  setError(formError);
  try {
    const data = Object.fromEntries(new FormData(form));
    data.deadline_at = new Date(data.deadline_at).toISOString();
    const task = await request("/api/tasks", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify(data),
    });
    selectedId = task.id;
    showDetail(task);
    suggestDeadline();
    refresh();
  } catch (error) {
    setError(formError, error.message);
  } finally {
    submit.disabled = false;
  }
});

fields.operation.addEventListener("change", toggleSearch);
toggleSearch();
suggestDeadline();
refresh();
setInterval(refresh, 1000);
