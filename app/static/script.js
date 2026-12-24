const $ = id => document.getElementById(id);
const root = $("products");
const dialog = $("dialog");
const confirmDialog = $("confirm-dialog");
const form = $("form");
const expanded = new Set();
let saveAction = null;
let pasteImageAction = null;
let confirmAction = null;
let previewURL = null;
const money = value => new Intl.NumberFormat("ru-RU", {
  style: "currency", currency: "RUB", maximumFractionDigits: 2,
}).format(Number(value));

function el(tag, className = "", text = "") {
  const node = document.createElement(tag);
  node.className = className;
  node.textContent = text;
  return node;
}

function plural(n, forms) {
  const mod10 = n % 10, mod100 = n % 100;
  return forms[mod10 === 1 && mod100 !== 11 ? 0 : mod10 >= 2 && mod10 <= 4 && !(mod100 >= 12 && mod100 <= 14) ? 1 : 2];
}

function button(label, handler, className = "outline") {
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

function setError(id, message = "") {
  $(id).textContent = message;
  $(id).hidden = !message;
}
function notify(message = "") { setError("notice", message); }
function formError(message = "") { setError("form-error", message); }

function field({label, name, value, type, multiline, required, maxLength, placeholder, step, min}) {
  const wrapper = el("label", "", label);
  const input = document.createElement(multiline ? "textarea" : "input");
  if (name) input.name = name;
  if (!multiline) input.type = type || "text";
  input.value = value ?? "";
  input.required = Boolean(required);
  if (maxLength) input.maxLength = maxLength;
  if (placeholder) input.placeholder = placeholder;
  if (step) input.step = step;
  if (min !== undefined) input.min = min;
  wrapper.append(input);
  return {wrapper, input};
}

function picture(src, alt = "Фотография товара") {
  const box = el("div", "picture");
  function placeholder() {
    box.replaceChildren();
    const label = el("span", "placeholder-photo", "Нет фото");
    box.append(label);
  }
  if (src) {
    const img = document.createElement("img");
    img.src = src;
    img.alt = alt;
    img.addEventListener("error", placeholder, {once:true});
    box.append(img);
  } else placeholder();
  return box;
}

function revokePreview() {
  if (previewURL) URL.revokeObjectURL(previewURL);
  previewURL = null;
}

function fileData(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onerror = () => reject(new Error("Не удалось прочитать изображение"));
    reader.onload = () => {
      const match = /\.(jpe?g|png|webp)$/i.exec(file.name);
      const fallback = match ? {jpg:"jpeg", jpeg:"jpeg", png:"png", webp:"webp"}[match[1].toLowerCase()] : "";
      const mime = ["image/jpeg","image/png","image/webp"].includes(file.type) ? file.type : "image/" + fallback;
      resolve("data:" + mime + ";base64," + String(reader.result).split(",")[1]);
    };
    reader.readAsDataURL(file);
  });
}

function imageEditor(product) {
  const wrapper = el("div");
  const heading = el("label", "", "Изображение товара");
  const input = document.createElement("input");
  input.type = "file";
  input.accept = "image/jpeg,image/png,image/webp,.jpg,.jpeg,.png,.webp";
  input.id = "product-image";
  input.hidden = true;
  heading.htmlFor = input.id;
  const area = el("div", "upload-area");
  const preview = el("div");
  const controls = el("div", "upload-controls");
  const help = el("p", "upload-help", "JPG, PNG, WebP · до 5 МБ");
  const hint = el("p", "upload-hint", "Или вставьте из буфера обмена: ");
  hint.append(el("kbd", "", "Ctrl + V"));
  hint.append(" / ", el("kbd", "", "⌘ + V"));
  let selectedFromClipboard = false;
  let selected = null, remove = false;
  const fileLabel = el("span","file-name");
  const chooseButton = button("Выбрать фото", () => input.click(), "outline");
  fileLabel.setAttribute("aria-live", "polite");
  function refresh(src) {
    preview.replaceChildren(picture(src, "Предпросмотр изображения"));
    clearButton.hidden = !src;
    fileLabel.textContent = selected ? (selectedFromClipboard ? "Фото из буфера обмена" : selected.name) : src ? "Фото загружено" : "Файл не выбран";
  }
  const clearButton = button("Убрать фото", () => {
    selected = null;
    selectedFromClipboard = false;
    remove = true;
    input.value = "";
    revokePreview();
    refresh(null);
  }, "quiet danger");
  function selectPhoto(file, fromClipboard = false) {
    formError();
    if (!file) return;
    if (!/\.(jpe?g|png|webp)$/i.test(file.name) && !["image/jpeg","image/png","image/webp"].includes(file.type)) {
      input.value = "";
      formError("Выберите изображение JPG, PNG или WebP");
      return;
    }
    if (file.size > 5 * 1024 * 1024) {
      input.value = "";
      formError("Размер изображения не должен превышать 5 МБ");
      return;
    }
    selected = file;
    selectedFromClipboard = fromClipboard;
    remove = false;
    input.value = "";
    revokePreview();
    previewURL = URL.createObjectURL(file);
    refresh(previewURL);
  }
  input.addEventListener("change", () => selectPhoto(input.files[0]));
  controls.append(input, chooseButton, fileLabel, hint, help, clearButton);
  area.append(preview, controls);
  wrapper.append(heading, area);
  refresh(product?.image_url || null);
  return {
    node: wrapper,
    paste(file) { selectPhoto(file, true); },
    async value() {
      if (selected) return await fileData(selected);
      if (remove) return null;
      return undefined;
    }
  };
}

function offerEditor() {
  const wrapper = el("section", "offer-editor");
  const head = el("div", "offer-editor-head");
  const rows = el("div");
  rows.style.display = "grid";
  rows.style.gap = "8px";
  function addRow() {
    if (rows.children.length >= 30) return formError("Можно добавить не более 30 предложений за раз");
    const row = el("div", "offer-editor-row");
    const url = field({label:"Ссылка на товар",type:"url",placeholder:"https://...",maxLength:2083});
    const price = field({label:"Цена, ₽",type:"number",min:"0.01",step:"0.01",placeholder:"0,00"});
    const remove = el("button", "icon-button", "×");
    remove.type = "button";
    remove.title = "Убрать предложение";
    remove.setAttribute("aria-label", "Убрать предложение из формы");
    remove.addEventListener("click", () => row.remove());
    row.append(url.wrapper, price.wrapper, remove);
    rows.append(row);
  }
  head.append(el("span","","Предложения"), button("＋ Добавить ссылку", addRow, "outline"));
  wrapper.append(head, rows);
  addRow();
  return {
    node: wrapper,
    value() {
      const result = [];
      for (const [index,row] of [...rows.children].entries()) {
        const [url,price] = [...row.querySelectorAll("input")].map(x => x.value.trim());
        if (!url && !price) continue;
        if (!url || !price) throw new Error("Заполните ссылку и цену в предложении № " + (index + 1));
        result.push({url,price});
      }
      return result;
    }
  };
}

function beginForm(title, nodes, onSave, onPasteImage = null) {
  $("dialog-title").textContent = title;
  $("fields").replaceChildren(...nodes);
  formError();
  saveAction = onSave;
  pasteImageAction = onPasteImage;
  dialog.showModal();
  $("fields").querySelector("input,textarea")?.focus();
}

function productForm(product) {
  const name = field({label:"Название",name:"name",value:product?.name,required:true,maxLength:150,placeholder:"Например, беспроводные наушники"});
  const description = field({label:"Описание (необязательно)",name:"description",value:product?.description,multiline:true,maxLength:2000});
  const image = imageEditor(product);
  const offers = product ? null : offerEditor();
  beginForm(product ? "Редактировать товар" : "Добавить товар",
    [name.wrapper,description.wrapper,image.node,...(offers ? [offers.node] : [])],
    async () => {
      const data = {name:name.input.value,description:description.input.value};
      if (offers) data.offers = offers.value();
      const photo = await image.value();
      if (photo !== undefined) data.image_data = photo;
      const saved = await api(product ? "/products/" + product.id : "/products", product ? "PUT" : "POST", data);
      if (!product && saved.offers.length) expanded.add(saved.id);
    },
    file => image.paste(file)
  );
}

function offerForm(product, offer) {
  const url = field({label:"Ссылка на товар",name:"url",type:"url",value:offer?.url,required:true,maxLength:2083,placeholder:"https://..."});
  const price = field({label:"Цена, ₽",name:"price",type:"number",value:offer?.price,required:true,step:"0.01",min:"0.01"});
  beginForm(offer ? "Редактировать предложение" : "Добавить предложение",
    [url.wrapper,price.wrapper], async () => {
      await api(offer ? "/offers/" + offer.id : "/products/" + product.id + "/offers", offer ? "PUT" : "POST", {url:url.input.value,price:price.input.value});
      expanded.add(product.id);
    }
  );
}

function closeDialog() { if (!$("save").disabled) dialog.close(); }
$("close-dialog").addEventListener("click", closeDialog);
$("cancel").addEventListener("click", closeDialog);
dialog.addEventListener("cancel", e => { if ($("save").disabled) e.preventDefault(); });
dialog.addEventListener("close", () => {
  if (dialog.open) return;
  pasteImageAction = null;
  revokePreview();
});
dialog.addEventListener("paste", event => {
  // Не перехватываем обычную вставку текста или ссылки.
  if (!dialog.open || !pasteImageAction || $("save").disabled || !event.clipboardData) return;
  const imageItem = [...event.clipboardData.items].find(item => item.kind === "file" && item.type.startsWith("image/"));
  const file = imageItem?.getAsFile() || [...event.clipboardData.files].find(item => item.type.startsWith("image/"));
  if (!file) return;
  event.preventDefault();
  pasteImageAction(file);
});
form.addEventListener("submit", async event => {
  event.preventDefault();
  if (!saveAction || $("save").disabled) return;
  $("save").disabled = true;
  formError();
  try {
    await saveAction();
    dialog.close();
    await load();
  } catch (error) { formError(error.message); }
  finally { $("save").disabled = false; }
});

function askDelete(path, title, message) {
  $("confirm-title").textContent = title;
  $("confirm-message").textContent = message;
  setError("confirm-error");
  confirmAction = async () => { await api(path,"DELETE"); };
  confirmDialog.showModal();
  $("cancel-confirm").focus();
}
function closeConfirm() { if (!$("confirm-delete").disabled) confirmDialog.close(); }
$("close-confirm").addEventListener("click",closeConfirm);
$("cancel-confirm").addEventListener("click",closeConfirm);
confirmDialog.addEventListener("cancel", e => { if ($("confirm-delete").disabled) e.preventDefault(); });
$("confirm-form").addEventListener("submit",async event => {
  event.preventDefault();
  if (!confirmAction || $("confirm-delete").disabled) return;
  $("confirm-delete").disabled = true;
  setError("confirm-error");
  try {
    await confirmAction();
    confirmDialog.close();
    await load();
  } catch(error) { setError("confirm-error",error.message); }
  finally { $("confirm-delete").disabled = false; }
});

const shops = {"Ozon":"ozon","Wildberries":"wb","Яндекс Маркет":"ym"};
function renderOffer(product, offer) {
  const row = el("div", "offer " + (shops[offer.marketplace] || "other"));
  const marketplace = el("div", "market", offer.marketplace);
  const link = el("a", "", "Открыть товар");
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
    button("Удалить", () => askDelete("/offers/" + offer.id, "Удалить предложение?", offer.marketplace + " · " + money(offer.price) + ". Удалить эту ссылку и цену?"), "outline danger"),
  );
  row.append(marketplace, price, date, actions);
  return row;
}

function renderProduct(product) {
  const card = el("article", "product");
  const top = el("div", "product-top");
  const info = el("div", "product-info");
  info.append(el("h3", "", product.name));
  if (product.description) info.append(el("p", "description", product.description));
  const controls = el("div", "product-controls");
  controls.append(
    button("＋ Предложение", () => offerForm(product), "red"),
    button("Изменить", () => productForm(product), "quiet"),
    button("Удалить", () => askDelete("/products/" + product.id,"Удалить товар?","Товар «" + product.name + "» будет удалён вместе со всеми предложениями и фотографией."), "quiet danger"),
  );
  info.append(controls);
  const priceArea = el("div","price-area");
  const priceBlock = el("div");
  if (product.min_price !== null) {
    priceBlock.append(el("span","from-label","Лучшая цена"),el("div","best-price",money(product.min_price)));
  } else {
    priceBlock.append(el("div","no-price","Нет цены"));
  }
  const toggle = el("button","toggle");
  toggle.type = "button";
  toggle.append(el("span","","Предложения (" + product.offers.length + ")"),el("span","chevron"));
  toggle.setAttribute("aria-controls","offers-" + product.id);
  priceArea.append(priceBlock,toggle);
  const staleCount = product.offers.filter(o => o.is_stale).length;
  if (staleCount) priceArea.append(el("span","stale-summary-chip",staleCount + " " + plural(staleCount,["цена требует","цены требуют","цен требуют"]) + " проверки"));
  top.append(picture(product.image_url,product.name),info,priceArea);
  const panel = el("section","offers-panel");
  panel.id = "offers-" + product.id;
  panel.setAttribute("aria-label","Предложения: " + product.name);
  const offers = [...product.offers].sort((a,b) => Number(a.price) - Number(b.price));
  if (!offers.length) panel.append(el("p", "no-offers", "Предложений пока нет."));
  for (const offer of offers) panel.append(renderOffer(product, offer));
  function updateExpanded() {
    const open = expanded.has(product.id);
    panel.hidden = !open;
    toggle.setAttribute("aria-expanded",String(open));
  }
  toggle.addEventListener("click",() => {
    if (expanded.has(product.id)) expanded.delete(product.id); else expanded.add(product.id);
    updateExpanded();
  });
  updateExpanded();
  card.append(top,panel);
  return card;
}

function render(products) {
  $("product-count").textContent = products.length;
  $("product-word").textContent = plural(products.length,["товар","товара","товаров"]);
  const allOffers = products.flatMap(p => p.offers);
  $("offer-count").textContent = allOffers.length;
  $("offer-word").textContent = plural(allOffers.length,["предложение","предложения","предложений"]);
  const staleCount = allOffers.filter(o => o.is_stale).length;
  $("stale-count").textContent = staleCount;
  $("stale-word").textContent = plural(staleCount,["цена требует","цены требуют","цен требуют"]) + " проверки";
  $("stale-summary").hidden = !staleCount;
  $("stale-dot").hidden = !staleCount;
  const ids = new Set(products.map(p=>p.id));
  for (const id of expanded) if (!ids.has(id)) expanded.delete(id);
  root.replaceChildren();
  if (!products.length) {
    const empty = el("div", "empty");
    empty.append(el("h3", "", "Вишлист пока пуст"),el("p","","Добавь первый товар, ссылки и цены."),
      button("＋ Добавить товар", () => productForm(), "red"));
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
  } catch (error) {
    if (id !== loadId) return;
    notify(error.message);
  }
}
$("add-product").addEventListener("click", () => productForm());
$("sort").addEventListener("change", load);
window.addEventListener("focus", () => { if (!dialog.open && !confirmDialog.open) load(); });
load();
