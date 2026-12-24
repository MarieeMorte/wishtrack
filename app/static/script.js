const $ = id => document.getElementById(id);
const root = $("products");
const dialog = $("dialog");
const confirmDialog = $("confirm-dialog");
const form = $("form");
const expanded = new Set();
const historyExpanded = new Set();
const historySelection = new Map();
const priorityNames = {high:"Очень хочу", normal:"Хочу", low:"Когда-нибудь"};
const detailMatch = /^\/wish\/(\d+)\/?$/.exec(location.pathname);
const detailId = detailMatch ? Number(detailMatch[1]) : null;
const shareDialog = $("share-dialog");
let view = "active";
let searchTimer = null;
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

function beginForm(title, nodes, onSave, onPasteImage = null, saveLabel = "Сохранить") {
  $("dialog-title").textContent = title;
  $("save").textContent = saveLabel;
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
  const priority = el("label","","Приоритет");
  const prioritySelect = document.createElement("select");
  for (const [value,label] of Object.entries(priorityNames)) {
    const option = el("option","",label);
    option.value = value;
    prioritySelect.append(option);
  }
  prioritySelect.value = product?.priority || "normal";
  priority.append(prioritySelect);
  const image = imageEditor(product);
  const offers = product ? null : offerEditor();
  beginForm(product ? "Редактировать товар" : "Добавить товар",
    [name.wrapper,description.wrapper,priority,image.node,...(offers ? [offers.node] : [])],
    async () => {
      const data = {name:name.input.value,description:description.input.value,priority:prioritySelect.value};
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

function archiveForm(product) {
  const price = field({label:"Фактическая стоимость покупки, ₽ (необязательно)",type:"number",min:"0",step:"0.01",placeholder:"Если известна"});
  beginForm("Желание исполнено!", [
    el("p","archive-help","«" + product.name + "» переместится в архив. В любой момент можно вернуть его в вишлист или удалить."),
    price.wrapper,
  ], async () => {
    await api("/products/" + product.id + "/archive","POST",{completed_price:price.input.value === "" ? null : price.input.value});
  }, null, "В архив");
}

function shareProduct(product) {
  const url = new URL("/wish/" + product.id, location.origin);
  $("share-link").value = url.href;
  $("share-feedback").hidden = true;
  $("share-local").hidden = !["localhost","127.0.0.1","[::1]","0.0.0.0"].includes(url.hostname);
  shareDialog.showModal();
  $("share-link").focus();
  $("share-link").select();
}
function closeShare() { shareDialog.close(); }
$("close-share").addEventListener("click",closeShare);
$("cancel-share").addEventListener("click",closeShare);
$("copy-share").addEventListener("click", async () => {
  const input = $("share-link");
  const feedback = $("share-feedback");
  try {
    if (!navigator.clipboard?.writeText) throw new Error("clipboard");
    await navigator.clipboard.writeText(input.value);
    feedback.textContent = "Ссылка скопирована.";
  } catch {
    input.focus(); input.select();
    try {
      if (!document.execCommand("copy")) throw new Error("copy");
      feedback.textContent = "Ссылка скопирована.";
    } catch { feedback.textContent = "Скопируйте выделенную ссылку вручную (Ctrl + C)."; }
  }
  feedback.hidden = false;
});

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
  if (offer.is_stale && !product.archived_at) date.append(el("span", "badge", "Возможно, устарела"));
  const actions = el("div", "offer-actions");
  if (!product.archived_at) actions.append(
    button("Актуальна", async () => { await api("/offers/" + offer.id + "/confirm", "POST"); await load(); }),
    button("Изменить", () => offerForm(product, offer)),
    button("Удалить", () => askDelete("/offers/" + offer.id, "Удалить предложение?", offer.marketplace + " · " + money(offer.price) + ". Удалить эту ссылку и цену? История сохранится."), "outline danger"),
  );
  row.append(marketplace, price, date, actions);
  return row;
}

const chartData = new WeakMap();
const chartObserver = typeof ResizeObserver === "function" ? new ResizeObserver(entries => {
  for (const entry of entries) drawHistoryChart(entry.target, chartData.get(entry.target));
}) : null;
function dateTime(value) {
  return new Date(value).toLocaleString("ru-RU",{year:"numeric",month:"2-digit",day:"2-digit",hour:"2-digit",minute:"2-digit"});
}
function drawHistoryChart(canvas, points) {
  if (!points || points.length < 2 || !canvas.isConnected || canvas.clientWidth < 10) return;
  const w = canvas.clientWidth, h = canvas.clientHeight;
  const ratio = Math.min(window.devicePixelRatio || 1,2);
  canvas.width = Math.round(w*ratio);
  canvas.height = Math.round(h*ratio);
  const ctx=canvas.getContext("2d");
  if (!ctx) return;
  ctx.scale(ratio,ratio);
  const vals = points.map(p=>Number(p.price));
  let low = Math.min(...vals), high=Math.max(...vals);
  const pad = Math.max((high-low)*.15, high*.045, 1);
  low = Math.max(0,low-pad); high+=pad;
  const left=w<380?66:92,right=18,top=18,bottom=32;
  const x = i => left + i*(w-left-right)/(vals.length-1);
  const y = v => top + (high-v)*(h-top-bottom)/(high-low);
  ctx.font="11px system-ui, sans-serif";
  ctx.textAlign="right";
  ctx.textBaseline="middle";
  for(let i=0;i<3;i++) {
    const v=low+(high-low)*i/2, yy=y(v);
    ctx.strokeStyle="#e9e0e5";ctx.lineWidth=1;
    ctx.beginPath();ctx.moveTo(left,yy);ctx.lineTo(w-right,yy);ctx.stroke();
    ctx.fillStyle="#716771";
    ctx.fillText(new Intl.NumberFormat("ru-RU",{maximumFractionDigits:2}).format(v)+" ₽",left-6,yy,left-10);
  }
  const gradient=ctx.createLinearGradient(0,top,0,h-bottom);
  gradient.addColorStop(0,"#73304725");gradient.addColorStop(1,"#73304702");
  ctx.beginPath();ctx.moveTo(x(0),h-bottom);
  vals.forEach((v,i)=>ctx.lineTo(x(i),y(v)));
  ctx.lineTo(x(vals.length-1),h-bottom);ctx.closePath();ctx.fillStyle=gradient;ctx.fill();
  ctx.beginPath(); vals.forEach((v,i)=>i?ctx.lineTo(x(i),y(v)):ctx.moveTo(x(i),y(v)));
  ctx.strokeStyle="#733047";ctx.lineWidth=2.5;ctx.lineJoin="round";ctx.lineCap="round";ctx.stroke();
  vals.forEach((v,i)=>{
    ctx.beginPath();ctx.arc(x(i),y(v),3.7,0,Math.PI*2);ctx.fillStyle="#c9a768";ctx.fill();
    ctx.strokeStyle="#733047";ctx.lineWidth=1.2;ctx.stroke();
  });
  const start = new Date(points[0].recorded_at).toLocaleDateString("ru-RU");
  const end = new Date(points.at(-1).recorded_at).toLocaleDateString("ru-RU");
  ctx.fillStyle="#716771";ctx.textBaseline="top";
  ctx.textAlign="left";ctx.fillText(start,left,h-bottom+8);
  ctx.textAlign="right";ctx.fillText(end,w-right,h-bottom+8);
}

function stopChart(container) {
  if (chartObserver) for (const canvas of container.querySelectorAll("canvas")) chartObserver.unobserve(canvas);
}
function showHistoryRecords(container, points) {
  stopChart(container);
  container.replaceChildren();
  if (points.length > 1) {
    const canvas=el("canvas","history-chart");
    canvas.setAttribute("role","img");
    canvas.setAttribute("aria-label","График изменения цены по сохранённым записям. Точные значения в таблице ниже.");
    chartData.set(canvas,points);
    container.append(canvas,el("p","history-caption","График по последовательности записей. Расстояния между точками не отражают длительность интервалов."));
    if (chartObserver) chartObserver.observe(canvas);
    requestAnimationFrame(()=>drawHistoryChart(canvas,points));
  } else {
    container.append(el("p","history-caption","Пока сохранена одна известная цена."));
  }
  const labels={baseline:"Последняя известная цена",created:"Добавлено",changed:"Цена изменена",relinked:"Ссылка / цена обновлены"};
  const table=el("table","history-records");
  const thead=el("thead"), hr=el("tr");
  for (const title of ["Дата","Событие","Цена"]) hr.append(el("th","",title));
  thead.append(hr);table.append(thead);
  const body=el("tbody");
  for (let i=points.length-1;i>=0;i--) {
    const p=points[i], row=el("tr"), price=el("td","",money(p.price));
    if(i>0){
      const diff=Number(p.price)-Number(points[i-1].price);
      if(Math.abs(diff)>0.001) price.append(el("span","history-delta "+(diff<0?"down":"up"),(diff<0?"−":"+")+money(Math.abs(diff))));
    }
    const event=el("td","",labels[p.kind]||p.kind);
    const link=el("a","history-link",p.marketplace);
    try {const u=new URL(p.url);if(["http:","https:"].includes(u.protocol)) link.href=u.href;} catch {}
    link.target="_blank";link.rel="noopener noreferrer";event.append(link);
    row.append(el("td","",dateTime(p.recorded_at)),event,price);body.append(row);
  }
  table.append(body);container.append(table);
}
async function loadHistory(product, panel) {
  stopChart(panel);
  panel.replaceChildren(el("p","history-caption","Загрузка…"));
  try {
    const points=await api("/products/"+product.id+"/history");
    if (!panel.isConnected || panel.hidden) return;
    if(!points.length){panel.replaceChildren(el("p","history-caption","История появится после добавления цены."));return;}
    const grouped=new Map();
    for(const point of points){
      if(!grouped.has(point.offer_id)) grouped.set(point.offer_id,[]);
      grouped.get(point.offer_id).push(point);
    }
    const head=el("div","history-head");
    head.append(el("h4","","История цен"));
    const label=el("label","","Предложение");
    const selector=document.createElement("select");
    const shopsCount={};
    for(const records of grouped.values()) {const shop=records.at(-1).marketplace; shopsCount[shop]=(shopsCount[shop]||0)+1;}
    for(const [id,records] of grouped){
      const last=records.at(-1), second=shopsCount[last.marketplace]>1?" · №"+id:"";
      const choice=el("option","",last.marketplace+second+(last.current_offer?"":" (удалено)"));
      choice.value=String(id);selector.append(choice);
    }
    const cheapest=[...product.offers].sort((a,b)=>Number(a.price)-Number(b.price))[0];
    const current=historySelection.get(product.id);
    const selected=grouped.has(current)?current:grouped.has(cheapest?.id)?cheapest.id:grouped.keys().next().value;
    selector.value=String(selected);
    label.append(selector);head.append(label);
    const container=el("div","history-content");panel.replaceChildren(head,container);
    function change(){const id=Number(selector.value);historySelection.set(product.id,id);showHistoryRecords(container,grouped.get(id));}
    selector.addEventListener("change",change);change();
  } catch(error) {
    if(panel.isConnected && !panel.hidden)panel.replaceChildren(el("p","form-error",error.message));
  }
}

function renderProduct(product) {
  const archived=Boolean(product.archived_at);
  const card = el("article", "product"+(archived?" archived":""));
  const top = el("div", "product-top");
  const info = el("div", "product-info");
  const titleRow=el("div","title-row");
  titleRow.append(el("h3", "", product.name),el("span","priority-chip priority-"+product.priority,priorityNames[product.priority]||priorityNames.normal));
  info.append(titleRow);
  if (product.description) info.append(el("p", "description", product.description));
  if (archived) {
    info.append(el("p","archived-meta","Исполнено: "+new Date(product.archived_at).toLocaleDateString("ru-RU")+
      (product.completed_price!==null?" · Покупка: "+money(product.completed_price):"")));
  }
  const controls = el("div", "product-controls");
  if(!archived) controls.append(button("＋ Предложение", () => offerForm(product), "red"));
  controls.append(
    button("Изменить", () => productForm(product), "quiet"),
    archived?button("Восстановить",async()=>{await api("/products/"+product.id+"/restore","POST");await load();},"outline"):button("Исполнено",()=>archiveForm(product),"outline"),
    button("Поделиться",()=>shareProduct(product),"share-button"),
    button("Удалить", () => askDelete("/products/" + product.id,"Удалить товар?","Товар «" + product.name + "» будет удалён вместе со всеми предложениями, фотографией и историей цен."), "quiet danger"),
  );
  info.append(controls);
  const priceArea = el("div","price-area");
  const priceBlock = el("div");
  if (product.min_price !== null) {
    priceBlock.append(el("span","from-label",archived?"Последняя лучшая цена":"Лучшая цена"),el("div","best-price",money(product.min_price)));
  } else priceBlock.append(el("div","no-price","Нет цены"));
  const toggle = el("button","toggle");
  toggle.type = "button";
  toggle.append(el("span","","Предложения (" + product.offers.length + ")"),el("span","chevron"));
  toggle.setAttribute("aria-controls","offers-" + product.id);
  const historyToggle=el("button","history-toggle","История цен");
  historyToggle.type="button";historyToggle.append(el("span","chevron"));historyToggle.setAttribute("aria-controls","history-"+product.id);
  priceArea.append(priceBlock,toggle,historyToggle);
  const staleCount = product.offers.filter(o => o.is_stale).length;
  if (staleCount && !archived) priceArea.append(el("span","stale-summary-chip",staleCount + " " + plural(staleCount,["цена требует","цены требуют","цен требуют"]) + " проверки"));
  top.append(picture(product.image_url,product.name),info,priceArea);
  const panel = el("section","offers-panel");
  panel.id = "offers-" + product.id;
  panel.setAttribute("aria-label","Предложения: " + product.name);
  const offers = [...product.offers].sort((a,b) => Number(a.price) - Number(b.price));
  if (!offers.length) panel.append(el("p", "no-offers", "Предложений пока нет."));
  for (const offer of offers) panel.append(renderOffer(product, offer));
  const historyPanel=el("section","history-panel");
  historyPanel.id="history-"+product.id;
  historyPanel.setAttribute("aria-label","История цен: "+product.name);
  function updateExpanded() {
    const open = expanded.has(product.id);
    panel.hidden = !open;toggle.setAttribute("aria-expanded",String(open));
  }
  function updateHistory() {
    const open=historyExpanded.has(product.id);
    historyPanel.hidden=!open;historyToggle.setAttribute("aria-expanded",String(open));
    if(open) loadHistory(product,historyPanel);else stopChart(historyPanel);
  }
  toggle.addEventListener("click",() => {
    if (expanded.has(product.id)) expanded.delete(product.id); else expanded.add(product.id);
    updateExpanded();
  });
  historyToggle.addEventListener("click",()=>{
    if(historyExpanded.has(product.id))historyExpanded.delete(product.id);else historyExpanded.add(product.id);
    updateHistory();
  });
  card.append(top,panel,historyPanel);
  updateExpanded();historyPanel.hidden=!historyExpanded.has(product.id);
  historyToggle.setAttribute("aria-expanded",String(!historyPanel.hidden));
  if(!historyPanel.hidden) requestAnimationFrame(()=>{if(historyPanel.isConnected)loadHistory(product,historyPanel);});
  return card;
}

function renderSummary(summary) {
  $("product-count").textContent = summary.active_count;
  $("product-word").textContent = plural(summary.active_count,["товар","товара","товаров"]);
  $("offer-count").textContent = summary.offer_count;
  $("offer-word").textContent = plural(summary.offer_count,["предложение","предложения","предложений"]);
  $("stale-count").textContent = summary.stale_count;
  $("stale-word").textContent = plural(summary.stale_count,["цена требует","цены требуют","цен требуют"]) + " проверки";
  $("stale-summary").hidden = !summary.stale_count;
  $("stale-dot").hidden = !summary.stale_count;
  $("active-count").textContent=summary.active_count;
  $("archive-count").textContent=summary.archived_count;
  $("wishlist-total").textContent=money(summary.total_price);
  $("priced-caption").textContent="По лучшим ценам · "+summary.priced_count+" из "+summary.active_count+" товаров с ценой";
}
function hasFilters() {
  return $("search").value.trim()||$("priority-filter").value||$("market-filter").value||$("min-price").value||$("max-price").value||$("stale-filter").checked;
}
function render(products) {
  stopChart(root);
  root.replaceChildren();
  if (!products.length) {
    const empty = el("div", "empty");
    if(detailId){empty.append(el("h3","","Желание не найдено"),el("p","","Возможно, товар был удалён."));}
    else if(hasFilters())empty.append(el("h3","","Ничего не найдено"),el("p","","Попробуй изменить поиск или фильтры."),button("Сбросить фильтры",resetFilters,"outline"));
    else if(view==="archived")empty.append(el("h3","","Архив пока пуст"),el("p","","После исполнения желания отметь его в карточке товара."));
    else empty.append(el("h3", "", "Вишлист пока пуст"),el("p","","Добавь первый товар, ссылки и цены."),button("＋ Добавить товар", () => productForm(), "red"));
    root.append(empty);
  } else for (const product of products) root.append(renderProduct(product));
}
function resetFilters() {
  for(const id of ["search","priority-filter","market-filter","min-price","max-price"])$(id).value="";
  $("stale-filter").checked=false;
  load();
}
function switchView(next) {
  if(view===next)return;
  view=next;
  $("active-tab").classList.toggle("active",view==="active");
  $("archive-tab").classList.toggle("active",view==="archived");
  $("active-tab").setAttribute("aria-pressed",String(view==="active"));
  $("archive-tab").setAttribute("aria-pressed",String(view==="archived"));
  $("archive-sort").hidden=view!=="archived";
  $("sort").value=view==="archived"?"archived_newest":"price_asc";
  resetFilters();
}
function filtersQuery(){
  const query=new URLSearchParams({status:view,sort:$("sort").value});
  for(const [id,name] of [["search","q"],["priority-filter","priority"],["market-filter","marketplace"],["min-price","min_price"],["max-price","max_price"]]){
    const value=$(id).value.trim();
    if(value)query.set(name,value);
  }
  if($("stale-filter").checked)query.set("stale_only","true");
  const count=["priority-filter","market-filter","min-price","max-price"].filter(id=>$(id).value!=="").length+Number($("stale-filter").checked);
  $("filter-count").hidden=!count;
  $("filter-count").textContent=count;
  return query;
}
let loadId = 0;
async function load() {
  const id = ++loadId;
  notify();
  try {
    if(detailId){
      const product=await api("/products/"+detailId);
      if(id!==loadId)return;
      document.title=product.name+" — WishTrack";
      render([product]);
    } else {
      const [products,summary]=await Promise.all([api("/products?"+filtersQuery()),api("/summary")]);
      if(id!==loadId)return;
      renderSummary(summary);render(products);
    }
  } catch (error) {
    if (id !== loadId) return;
    if(detailId){render([]);notify(error.message);}
    else notify(error.message);
  }
}
function scheduleLoad(){clearTimeout(searchTimer);searchTimer=setTimeout(load,220);}
if(detailId){
  $("hero").hidden=true;$("list-controls").hidden=true;$("shared-header").hidden=false;
  expanded.add(detailId);
}else{
  $("add-product").addEventListener("click", () => productForm());
  $("active-tab").addEventListener("click",()=>switchView("active"));
  $("archive-tab").addEventListener("click",()=>switchView("archived"));
  $("reset-filters").addEventListener("click",resetFilters);
  for(const id of ["search","min-price","max-price"])$(id).addEventListener("input",scheduleLoad);
  for(const id of ["sort","priority-filter","market-filter","stale-filter"])$(id).addEventListener("change",load);
}
window.addEventListener("focus", () => { if (!dialog.open && !confirmDialog.open && !shareDialog.open) load(); });
load();
