const $ = id => document.getElementById(id);
const root = $("products");
const dialog = $("dialog");
const form = $("form");
let saveAction = null;
const money = value => new Intl.NumberFormat("ru-RU", {
  style: "currency", currency: "RUB", maximumFractionDigits: 2,
}).format(Number(value));

function el(tag, className = "", text = "") {
  const node = document.createElement(tag);
  node.className = className;
  node.textContent = text;
  return node;
}

function button(label, handler, className = "ghost") {
  const node = el("button", "button " + className, label);
  node.type = "button";
  node.addEventListener("click", async () => {
    node.disabled = true;
    try { await handler(); }
    catch (error) { notify(error.message); }
    finally { node.disabled = false; }
  });
  return node;
}

async function api(path, method = "GET", data) {
  const options = { method };
  if (data !== undefined) {
    options.headers = { "Content-Type": "application/json" };
    options.body = JSON.stringify(data);
  }
  let response;
  try { response = await fetch("/api" + path, options); }
  catch { throw new Error("Сервер недоступен. Проверьте запуск приложения."); }
  if (!response.ok) {
    const body = await response.json().catch(() => ({}));
    let detail = body.detail;
    if (Array.isArray(detail)) detail = detail.map(x => x.msg).join("; ");
    throw new Error(detail || "Ошибка сервера (" + response.status + ")");
  }
  return response.status === 204 ? null : response.json();
}

function notify(message = "") {
  $("notice").textContent = message;
  $("notice").hidden = !message;
}
function formError(message = "") {
  $("form-error").textContent = message;
  $("form-error").hidden = !message;
}
function openForm(title, fields, onSave) {
  $("dialog-title").textContent = title;
  $("fields").replaceChildren();
  formError();
  for (const field of fields) {
    const label = el("label", "", field.label);
    const input = document.createElement(field.multiline ? "textarea" : "input");
    input.name = field.name;
    if (!field.multiline) input.type = field.type || "text";
    input.value = field.value ?? "";
    input.required = Boolean(field.required);
    if (field.maxLength) input.maxLength = field.maxLength;
    if (field.placeholder) input.placeholder = field.placeholder;
    if (field.step) input.step = field.step;
    if (field.min !== undefined) input.min = field.min;
    label.append(input);
    $("fields").append(label);
  }
  saveAction = onSave;
  dialog.showModal();
  $("fields").querySelector("input,textarea")?.focus();
}

function productForm(product) {
  openForm(product ? "Редактировать товар" : "Добавить товар", [
    {label:"Название", name:"name", value:product?.name, required:true, maxLength:150, placeholder:"Например, беспроводные наушники"},
    {label:"Описание (необязательно)", name:"description", value:product?.description, multiline:true, maxLength:2000},
  ], async data => {
    await api(product ? "/products/" + product.id : "/products", product ? "PUT" : "POST", data);
  });
}

function offerForm(product, offer) {
  openForm(offer ? "Редактировать предложение" : "Добавить ссылку и цену", [
    {label:"Ссылка на товар", name:"url", type:"url", value:offer?.url, required:true, placeholder:"https://..."},
    {label:"Цена, ₽", name:"price", type:"number", value:offer?.price, required:true, step:"0.01", min:"0.01"},
  ], async data => {
    await api(offer ? "/offers/" + offer.id : "/products/" + product.id + "/offers", offer ? "PUT" : "POST", data);
  });
}

function closeDialog() {
  if (!$("save").disabled) dialog.close();
}
$("close-dialog").addEventListener("click", closeDialog);
$("cancel").addEventListener("click", closeDialog);
dialog.addEventListener("cancel", e => {
  if ($("save").disabled) e.preventDefault();
});
form.addEventListener("submit", async event => {
  event.preventDefault();
  if (!saveAction || $("save").disabled) return;
  const data = Object.fromEntries(new FormData(form));
  $("save").disabled = true;
  formError();
  try {
    await saveAction(data);
    dialog.close();
    await load();
  } catch (error) {
    formError(error.message);
  } finally { $("save").disabled = false; }
});

async function remove(path, message) {
  if (window.confirm(message)) {
    await api(path, "DELETE");
    await load();
  }
}

function renderOffer(product, offer) {
  const row = el("div", "offer");
  const marketplace = el("div", "market", offer.marketplace);
  const link = el("a", "", "Открыть товар ↗");
  try {
    const url = new URL(offer.url);
    if (["http:", "https:"].includes(url.protocol)) link.href = url.href;
  } catch {}
  link.target = "_blank";
  link.rel = "noopener noreferrer";
  marketplace.append(link);
  const price = el("div", "offer-price", money(offer.price));
  if (Number(offer.price) === Number(product.min_price)) price.append(el("small", "badge best", "Лучшая"));
  const date = el("div", "offer-date");
  date.append(el("span", "", "Проверено: " + new Date(offer.updated_at).toLocaleDateString("ru-RU")));
  if (offer.is_stale) date.append(el("span", "badge", "Возможно, устарела"));
  const actions = el("div", "offer-actions");
  actions.append(
    button("Актуальна", async () => { await api("/offers/" + offer.id + "/confirm", "POST"); await load(); }),
    button("Изменить", () => offerForm(product, offer)),
    button("Удалить", () => remove("/offers/" + offer.id, "Удалить это предложение?"), "ghost danger"),
  );
  row.append(marketplace, price, date, actions);
  return row;
}

function renderProduct(product) {
  const card = el("article", "product");
  const top = el("div", "product-top");
  const heading = el("div");
  heading.append(el("h3", "", product.name));
  if (product.description) heading.append(el("p", "description", product.description));
  const controls = el("div", "product-controls");
  controls.append(
    button("＋ Предложение", () => offerForm(product), "primary"),
    button("Изменить", () => productForm(product)),
    button("Удалить", () => remove("/products/" + product.id, "Удалить товар вместе со всеми предложениями?"), "ghost danger"),
  );
  top.append(heading, controls);
  card.append(top);
  const price = el("div", "best-price");
  price.append(product.min_price === null ? "Цена пока не указана" : money(product.min_price));
  if (product.min_price !== null) price.append(el("small", "", "  минимальная указанная цена"));
  card.append(price);
  const offers = [...product.offers].sort((a,b) => Number(a.price) - Number(b.price));
  if (!offers.length) card.append(el("p", "no-offers", "Добавьте хотя бы одну ссылку и цену."));
  for (const offer of offers) card.append(renderOffer(product, offer));
  return card;
}

function render(products) {
  $("product-count").textContent = products.length;
  const allOffers = products.flatMap(p => p.offers);
  $("offer-count").textContent = allOffers.length;
  $("stale-count").textContent = allOffers.filter(o => o.is_stale).length;
  root.replaceChildren();
  if (!products.length) {
    const empty = el("div", "empty");
    empty.append(el("h3", "", "Пока нет товаров"), el("p", "", "Добавьте первое желание и сохраните предложения магазинов."),
      button("＋ Добавить товар", () => productForm(), "primary"));
    root.append(empty);
  } else {
    for (const product of products) root.append(renderProduct(product));
  }
}

let loadId = 0;
async function load() {
  const id = ++loadId;
  notify();
  try {
    const products = await api("/products?sort=" + encodeURIComponent($("sort").value));
    if (id !== loadId) return;
    render(products);
    $("connection").textContent = "Сервис доступен";
    $("connection").classList.add("online");
  } catch (error) {
    if (id !== loadId) return;
    notify(error.message);
    $("connection").textContent = "Нет подключения";
    $("connection").classList.remove("online");
  }
}
$("add-product").addEventListener("click", () => productForm());
$("sort").addEventListener("change", load);
window.addEventListener("focus", () => { if (!dialog.open) load(); });
load();
