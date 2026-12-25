(() => {
"use strict";

// Проверяем согласованность разметки и скрипта ДО обращения к элементам.
const REQUIRED_IDS = ["account-nav", "find-users-form", "find-users-query", "find-users-btn", "find-users-suggestions", "find-users-status", "find-users-options", "find-users-all", "my-list-link", "subscriptions-btn", "reservations-btn", "account-name", "tg-nav", "login-btn", "register-btn", "logout-btn", "theme-toggle", "welcome", "tg-welcome", "welcome-login", "welcome-register", "setup-message", "workspace", "hero", "list-title", "hero-profile", "visibility-status", "product-count", "product-word", "offer-count", "offer-word", "stale-summary", "stale-count", "stale-word", "wishlist-total", "priced-caption", "add-product", "subscribe-list", "owner-tools", "share-list", "settings-btn", "stats-btn", "backup-btn", "list-controls", "active-tab", "active-count", "archive-tab", "archive-count", "deferred-tab", "deferred-count", "search", "sort", "manual-sort", "archive-sort", "manual-hint", "filter-box", "filter-count", "priority-filter", "market-filter", "min-price", "max-price", "stale-filter", "reset-filters", "shared-header", "back-to-list", "subscribe-detail", "notice", "products", "dialog", "form", "dialog-title", "close-dialog", "fields", "form-error", "cancel", "save", "confirm-dialog", "confirm-form", "confirm-title", "close-confirm", "confirm-message", "confirm-error", "cancel-confirm", "confirm-delete", "share-dialog", "share-title", "close-share", "share-label-text", "share-link", "share-feedback", "cancel-share", "copy-share", "panel-dialog", "panel-title", "close-panel", "panel-content"];
const refreshParameter = "_wt_refresh";
const recoveryAttempt = new URL(location.href).searchParams.has(refreshParameter);
const revision = document.querySelector('meta[name="wishtrack-ui"]')?.content
  || document.currentScript?.src || "unversioned";
console.info("WishTrack UI:", revision);
function freshPage(){
  const url=new URL(location.href);
  url.searchParams.set(refreshParameter,String(Date.now()));
  document.body.style.visibility="hidden";
  location.replace(url.href);
}
function recoveryNotice(message, replacePage=false){
  let banner=document.getElementById("page-recovery");
  if(!banner || !banner.querySelector(".recovery-text")){
    banner?.remove();
    banner=document.createElement("section");
    banner.id="page-recovery";banner.className="shell recovery-notice";
    banner.setAttribute("role","alert");
    const text=document.createElement("p");text.className="recovery-text";
    const refresh=document.createElement("button");
    refresh.type="button";refresh.className="button red";refresh.textContent="Обновить страницу";
    refresh.addEventListener("click",freshPage);
    banner.append(text,refresh);
  }
  banner.querySelector(".recovery-text").textContent=message;
  if(replacePage){document.body.replaceChildren(banner);document.body.style.visibility="visible";}
  else if(!banner.isConnected)document.body.prepend(banner);
}
// Постоянные элементы принадлежат конкретному документу. Храним ссылки,
// а не ищем их снова после каждого асинхронного запроса.
const shellNodes = new Map(REQUIRED_IDS.map(id=>[id,document.getElementById(id)]));
const missing=REQUIRED_IDS.filter(id=>!shellNodes.get(id));
if(shellNodes.get("find-users-form") && shellNodes.get("find-users-form").tagName!=="FORM")missing.push("find-users-form (тип элемента)");
if(shellNodes.get("stale-filter") && shellNodes.get("stale-filter").tagName!=="SELECT")missing.push("stale-filter (тип элемента)");
if(missing.length){
  console.warn("WishTrack: несовместимая версия страницы, отсутствуют элементы",missing);
  if(!recoveryAttempt){freshPage();}
  else recoveryNotice("Страница устарела. Обнови её ещё раз после завершения обновления приложения.",true);
  return;
}
if(new URL(location.href).searchParams.has(refreshParameter)){
  const url=new URL(location.href);url.searchParams.delete(refreshParameter);
  history.replaceState(history.state,"",url.href);
}
const $ = id => shellNodes.get(id);
const root = $("products");
const dialog = $("dialog");
const confirmDialog = $("confirm-dialog");
const form = $("form");
const expanded = new Set();
const historyExpanded = new Set();
const commentsExpanded = new Set();
const commentDrafts = new Map();
const historySelection = new Map();
const priorityNames = {high:"Очень хочу", normal:"Хочу", low:"Когда-нибудь"};
const detailMatch = /^\/wish\/(\d+)\/?$/.exec(location.pathname);
const detailId = detailMatch ? Number(detailMatch[1]) : null;
const shareDialog = $("share-dialog");
const profileMatch = /^\/u\/([a-zA-Z0-9_]+)\/?$/.exec(location.pathname);
const profileUsername = profileMatch ? profileMatch[1].toLowerCase() : null;
const panelDialog = $("panel-dialog");
let user = null, profile = null, ownsList = false, setupRequired = false, ready = false;
let initialized = false, checkingSession = false, navigatingAway = false;
let loadId = 0;
let telegramEnabled = false, telegramLinked = false, hasPassword = false, telegramFlow = null;
class PageInactive extends Error {}
class UserFacingError extends Error {}
function shellIntact(){
  return REQUIRED_IDS.every(id=>{
    const node=shellNodes.get(id);
    return node.isConnected && document.getElementById(id)===node;
  });
}
function invalidatePage(){
  navigatingAway=true;ready=false;++loadId;clearTimeout(searchTimer);
  if(telegramFlow)stopTelegramTimers(telegramFlow);
  shellObserver.disconnect();
}
function ensureActivePage(){
  if(navigatingAway)return false;
  if(shellIntact())return true;
  console.error("WishTrack: DOM изменился после загрузки",revision,
    REQUIRED_IDS.filter(id=>!shellNodes.get(id).isConnected||document.getElementById(id)!==shellNodes.get(id)));
  invalidatePage();
  if(!recoveryAttempt)freshPage();
  else recoveryNotice("Не удалось восстановить страницу. Обнови её вручную.",true);
  return false;
}
function assertActivePage(){
  if(!ensureActivePage())throw new PageInactive();
}
const shellObserver=new MutationObserver(()=>{ensureActivePage();});
// Наблюдаем только структуру, а не изменения текста, стилей или hidden.
shellObserver.observe(document.body,{childList:true,subtree:true,attributes:true,attributeFilter:["id"]});
function ownerQuery(query = new URLSearchParams()) {
  if (profileUsername) query.set("username",profileUsername);
  return query;
}
let view = "active";
let activeSort = "manual";
let freezingOrder = false;
let renderedSort = null;
let renderedView = null;
let savingOrder = false;
let searchTimer = null;
let saveAction = null;
let pasteImageAction = null;
let confirmAction = null;
let previewURL = null;
const money = value => new Intl.NumberFormat("ru-RU", {
  style: "currency", currency: "RUB", minimumFractionDigits: 2, maximumFractionDigits: 2,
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
    catch (error) { notify(userMessage(error)); }
    finally { node.disabled = false; }
  });
  return node;
}

async function api(path, method = "GET", data) {
  assertActivePage();
  const options = { method, cache:"no-store", headers: {"X-WishTrack-Request":"1"} };
  if (data !== undefined) {
    options.headers["Content-Type"] = "application/json";
    options.body = JSON.stringify(data);
  }
  let response;
  try { response = await fetch("/api" + path, options); }
  catch { assertActivePage(); throw new UserFacingError("Сервер недоступен. Проверьте запуск приложения."); }
  assertActivePage();
  if (!response.ok) {
    const body = await response.json().catch(() => ({}));
    let detail = body.detail;
    if (Array.isArray(detail)) detail = detail.map(x => x.msg).join("; ");
    assertActivePage();
    const error = new UserFacingError(detail || "Ошибка сервера (" + response.status + ")");
    error.status = response.status;
    throw error;
  }
  const result = response.status === 204 ? null : await response.json();
  assertActivePage();
  return result;
}

function userMessage(error){
  if(error instanceof PageInactive)return "";
  // Только предусмотренные приложением ошибки показываем пользователю.
  // Неизвестные ошибки, даже полученные в другом JS-контексте,
  // остаются диагностикой в консоли, а не частью интерфейса.
  const message=error?.message;
  if(error instanceof UserFacingError && typeof message==="string" &&
     !/Cannot (?:set|read) properties|(?:Type|Reference|Syntax|Range)Error|Traceback/i.test(message)){
    return message;
  }
  console.error("WishTrack: ошибка интерфейса",revision,error);
  return "Не удалось выполнить действие. Обнови страницу и попробуй снова.";
}
function setError(id, message = "") {
  if(!ensureActivePage())return;
  const target=$(id);
  if(!target){if(message)recoveryNotice(message);return;}
  target.textContent=message;target.hidden=!message;
}
function notify(message = "") {
  if(!ensureActivePage())return;
  if(message&&$("workspace").hidden){recoveryNotice(message);return;}
  setError("notice",message);
}
function formError(message = "") { setError("form-error", message); }
window.addEventListener("error",event=>{
  if(event.error&&ensureActivePage())recoveryNotice(userMessage(event.error));
});
window.addEventListener("unhandledrejection",event=>{
  if(ensureActivePage())recoveryNotice(userMessage(event.reason));
});

function priceValidation(input){
  input.setCustomValidity("");
  let message="";
  const value=input.valueAsNumber, minimum=Number(input.dataset.priceMinimum??input.min??0);
  if(input.validity.badInput)message="Введите корректную цену.";
  else if(input.validity.valueMissing)message="Укажите цену.";
  else if(input.value!==""&&!Number.isFinite(value))message="Введите корректную цену.";
  else if(input.value!==""&&value<minimum)message=minimum===0?"Цена не может быть отрицательной.":"Цена должна быть больше нуля.";
  else if(input.validity.rangeOverflow)message="Цена слишком большая.";
  else if(input.value!==""&&value!==Number(value.toFixed(2)))message="Укажите не более двух знаков после запятой.";
  input.setCustomValidity(message);
  return message;
}
let priceFieldSequence=0;
function configurePrice(input){
  input.dataset.priceMinimum=input.min||"0";
  input.step="any"; // Дробные цены допустимы, шаг в рубль задают наши стрелки.
  input.max="9999999999.99";
  input.inputMode="decimal";
  input.classList.add("price-input");
  const shell=el("span","price-stepper");
  input.before(shell);shell.append(input);
  const arrows=el("span","price-step-arrows");
  shell.append(arrows);
  const minimum=Math.round(Number(input.dataset.priceMinimum)*100);
  const maximum=Math.round(Number(input.max)*100);
  let shownMessage="";
  function update(){
    const message=priceValidation(input);
    if(shownMessage&&dialog.open&&form.contains(input)&&$("form-error").textContent===shownMessage){
      formError(message);
      shownMessage=message;
    }
  }
  function formatPrice(){
    if(!priceValidation(input)&&input.value!==""){
      const formatted=input.valueAsNumber.toFixed(2);
      if(input.value!==formatted)input.value=formatted;
    }
    update();
  }
  function stepPrice(direction){
    // Считаем в целых копейках, меняя только рублёвую часть.
    // При попадании за границу оставляем последнее допустимое значение.
    if(input.disabled||input.readOnly||input.validity.badInput)return;
    const empty=input.value==="";
    if(empty&&direction<0)return;
    if(!empty&&priceValidation(input))return;
    const current=empty?0:Math.round(input.valueAsNumber*100);
    const next=current+direction*100;
    if(next<minimum||next>maximum)return;
    const formatted=(next/100).toFixed(2);
    if(input.value!==formatted){
      input.value=formatted;
      input.dispatchEvent(new Event("input",{bubbles:true}));
    }
  }
  function makeArrow(direction){
    const control=el("button","price-step "+(direction>0?"price-up":"price-down"));
    control.type="button";
    const title=direction>0?"Увеличить цену на 1 ₽":"Уменьшить цену на 1 ₽";
    control.title=title;control.setAttribute("aria-label",title);
    let hold=null,repeat=null;
    function stop(){
      clearTimeout(hold);clearInterval(repeat);hold=null;repeat=null;
      control.classList.remove("pressed");
    }
    control.addEventListener("pointerdown",event=>{
      if(event.button!==0)return;
      event.preventDefault();
      stop();
      // Не теряем фокус и не запускаем повторное форматирование при клике.
      if(document.activeElement!==input)input.focus({preventScroll:true});
      control.setPointerCapture(event.pointerId);
      control.classList.add("pressed");
      stepPrice(direction);
      hold=setTimeout(()=>{
        repeat=setInterval(()=>{
          if(!control.isConnected||!control.getClientRects().length){stop();return;}
          stepPrice(direction);
        },95);
      },380);
    });
    for(const name of ["pointerup","pointercancel","lostpointercapture"])control.addEventListener(name,stop);
    // Клавиатурный или вспомогательный клик (клик мышью уже учтён при pointerdown).
    control.addEventListener("click",event=>{if(event.detail===0)stepPrice(direction);});
    return control;
  }
  arrows.append(makeArrow(1),makeArrow(-1));
  input.addEventListener("keydown",event=>{
    if(event.key!=="ArrowUp"&&event.key!=="ArrowDown")return;
    event.preventDefault();stepPrice(event.key==="ArrowUp"?1:-1);
  });
  input.addEventListener("input",update);
  input.addEventListener("blur",formatPrice);
  input.addEventListener("invalid",event=>{
    const message=priceValidation(input);
    if(message&&dialog.open&&form.contains(input)){
      event.preventDefault();
      shownMessage=message;
      formError(message);
      input.focus();
    }
  });
  formatPrice();
}

function field({label, name, value, type, multiline, required, maxLength, placeholder, step, min}) {
  const numeric=type==="number"&&min!==undefined;
  const wrapper=numeric?el("div","price-field"):el("label","",label);
  const input = document.createElement(multiline ? "textarea" : "input");
  if (name) input.name = name;
  if (!multiline) input.type = type || "text";
  // Не заполняем поисковые поля и данные товаров из истории браузера.
  // В authForm явно разрешаем менеджеру паролей нужные поля.
  input.autocomplete="off";
  if(type==="search"||type==="url"){input.spellcheck=false;input.autocapitalize="off";}
  input.value = value ?? "";
  input.required = Boolean(required);
  if (maxLength) input.maxLength = maxLength;
  if (placeholder) input.placeholder = placeholder;
  if (step) input.step = step;
  if (min !== undefined) input.min = min;
  if(numeric){
    input.id="price-field-"+(++priceFieldSequence);
    const caption=el("label","",label);caption.htmlFor=input.id;
    wrapper.append(caption);
  }
  wrapper.append(input);
  if(numeric)configurePrice(input);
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

function avatarPicture(person) {
  const box=el("span","profile-avatar");
  const initials=(person?.display_name || person?.username || "?").trim().split(/\s+/).slice(0,2).map(s=>Array.from(s)[0]||"").join("").toUpperCase();
  const fallback=()=>box.replaceChildren(el("span","avatar-initials",initials));
  if(person?.avatar_url){
    const img=el("img");img.alt="Аватар "+person.display_name;img.src=person.avatar_url;
    img.addEventListener("error",fallback,{once:true});box.append(img);
  }else fallback();
  return box;
}
function birthLabel(value){
  if(!/^\d{2}-\d{2}$/.test(value||""))return "";
  return new Date("2000-"+value+"T12:00:00").toLocaleDateString("ru-RU",{day:"numeric",month:"long"});
}
function renderProfile(){
  const target=$("hero-profile");
  target.replaceChildren();
  target.hidden=!!detailId||!profile;
  $("hero").classList.toggle("visitor-hero",!ownsList&&!target.hidden);
  if(target.hidden)return;
  const details=el("div","hero-profile-text");
  const name=el("div","profile-name");
  name.append(el("strong","",profile.display_name));
  name.append(el("span","profile-handle","@"+profile.username));
  details.append(name);
  if(profile.bio)details.append(el("p","profile-bio",profile.bio));
  const birthday=birthLabel(profile.birthday_public);
  if(birthday)details.append(el("p","profile-birthday","День рождения: "+birthday));
  target.append(avatarPicture(profile),details);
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

function imageEditor(product, headingText = "Изображение товара") {
  const wrapper = el("div");
  const heading = el("label", "", headingText);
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
    const price = field({label:"Цена, ₽",type:"number",min:"0.01",step:"1",placeholder:"Необязательно"});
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
        if (!url) throw new UserFacingError("Укажите ссылку в предложении № " + (index + 1));
        result.push({url,price:price||null});
      }
      return result;
    }
  };
}

function beginForm(title, nodes, onSave, onPasteImage = null, saveLabel = "Сохранить", authStyle = false) {
  if(!ensureActivePage())return;
  dialog.classList.toggle("auth-dialog", authStyle);
  form.autocomplete=authStyle?"on":"off";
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
  const name = field({label:"Название",name:"wishtrack_wish_title",value:product?.name,required:true,maxLength:150,placeholder:"Например, беспроводные наушники"});
  const description = field({label:"Описание (необязательно)",name:"wishtrack_wish_description",value:product?.description,multiline:true,maxLength:2000});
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
      await api(product ? "/products/" + product.id : "/products", product ? "PUT" : "POST", data);
    },
    file => image.paste(file)
  );
}

function offerForm(product, offer) {
  const url = field({label:"Ссылка на товар",name:"wishtrack_offer_url",type:"url",value:offer?.url,required:true,maxLength:2083,placeholder:"https://..."});
  const price = field({label:"Цена, ₽",name:"wishtrack_offer_price",type:"number",value:offer?.price,step:"1",min:"0.01",placeholder:"Необязательно"});
  beginForm(offer ? "Редактировать предложение" : "Добавить предложение",
    [url.wrapper,price.wrapper], async () => {
      await api(offer ? "/offers/" + offer.id : "/products/" + product.id + "/offers", offer ? "PUT" : "POST", {url:url.input.value,price:price.input.value||null});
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
  } catch (error) { formError(userMessage(error)); }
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
  } catch(error) { setError("confirm-error",userMessage(error)); }
  finally { $("confirm-delete").disabled = false; }
});

const shops = {"Ozon":"ozon","Wildberries":"wb","Яндекс Маркет":"ym"};

function archiveForm(product) {
  const price = field({label:"Фактическая стоимость покупки, ₽ (необязательно)",type:"number",min:"0",step:"1",placeholder:"Если известна"});
  beginForm("Желание исполнено!", [
    el("p","archive-help","«" + product.name + "» переместится в раздел «Исполнено». В любой момент можно вернуть его в вишлист или удалить."),
    price.wrapper,
    el("p","upload-help",product.min_price!==null
      ?"Если оставить поле пустым, будет учтена лучшая цена из карточки: "+money(product.min_price)+"."
      :"Если оставить поле пустым, стоимость не будет учтена, поскольку в карточке нет цен."),
  ], async () => {
    await api("/products/" + product.id + "/archive","POST",{completed_price:price.input.value === "" ? null : price.input.value});
  }, null, "В исполненные");
}

function deferForm(product){
  beginForm("В архив", [el("p","archive-help","«"+product.name+"» будет временно скрыто из активного вишлиста. Ссылки, цены, фото и история сохранятся. Желание можно вернуть в любой момент.")],
    async()=>{await api("/products/"+product.id+"/archive","POST",{kind:"deferred"});},null,"В архив");
}

function shareProduct(product) { openShare("/wish/"+product.id,"Поделиться желанием","Ссылка на товар"); }
function openShare(path,title,label) {
  $("share-title").textContent=title;
  $("share-label-text").textContent=label;
  const url = new URL(path, location.origin);
  $("share-link").value = url.href;
  $("share-feedback").hidden = true;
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
  const marketplace = el("div", "market");
  const link = el("a", "", offer.marketplace);
  try {
    const url = new URL(offer.url);
    if (["http:", "https:"].includes(url.protocol)) link.href = url.href;
  } catch {}
  link.target = "_blank";
  link.rel = "noopener noreferrer";
  marketplace.append(link);
  const price = el("div", "offer-price"+(offer.price===null?" no-offer-price":""), offer.price===null?"Цена не указана":money(offer.price));
  if (offer.price!==null && product.min_price!==null && Number(offer.price) === Number(product.min_price)) price.append(el("small", "badge best", "Лучшая"));
  const date = el("div", "offer-date");
  date.append(el("span", "", "Проверено: " + new Date(offer.updated_at).toLocaleDateString("ru-RU")));
  if (offer.is_stale && !product.archived_at) date.append(el("span", "badge", "Возможно, устарела"));
  const actions = el("div", "offer-actions");
  if (product.can_edit_offers) actions.append(
    ...(offer.price===null?[]:[button("Актуальна", async () => { await api("/offers/" + offer.id + "/confirm", "POST"); await load(); })]),
    button("Изменить", () => offerForm(product, offer)),
    button("Удалить", () => askDelete("/offers/" + offer.id, "Удалить предложение?", offer.marketplace + " · " + (offer.price===null?"Цена не указана":money(offer.price)) + ". Удалить это предложение? История цен сохранится."), "outline danger"),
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
  const dark=document.documentElement.dataset.theme==="dark";
  const chartGrid=dark?"#503c50":"#e9e0e5", chartText=dark?"#c5b3c5":"#716771", chartLine=dark?"#e28da9":"#862B4A";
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
    ctx.strokeStyle=chartGrid;ctx.lineWidth=1;
    ctx.beginPath();ctx.moveTo(left,yy);ctx.lineTo(w-right,yy);ctx.stroke();
    ctx.fillStyle=chartText;
    ctx.fillText(new Intl.NumberFormat("ru-RU",{maximumFractionDigits:2}).format(v)+" ₽",left-6,yy,left-10);
  }
  const gradient=ctx.createLinearGradient(0,top,0,h-bottom);
  gradient.addColorStop(0,"#862B4A25");gradient.addColorStop(1,"#862B4A02");
  ctx.beginPath();ctx.moveTo(x(0),h-bottom);
  vals.forEach((v,i)=>ctx.lineTo(x(i),y(v)));
  ctx.lineTo(x(vals.length-1),h-bottom);ctx.closePath();ctx.fillStyle=gradient;ctx.fill();
  ctx.beginPath(); vals.forEach((v,i)=>i?ctx.lineTo(x(i),y(v)):ctx.moveTo(x(i),y(v)));
  ctx.strokeStyle=chartLine;ctx.lineWidth=2.5;ctx.lineJoin="round";ctx.lineCap="round";ctx.stroke();
  vals.forEach((v,i)=>{
    ctx.beginPath();ctx.arc(x(i),y(v),3.7,0,Math.PI*2);ctx.fillStyle="#D6B05D";ctx.fill();
    ctx.strokeStyle=chartLine;ctx.lineWidth=1.2;ctx.stroke();
  });
  const start = new Date(points[0].recorded_at).toLocaleDateString("ru-RU");
  const end = new Date(points.at(-1).recorded_at).toLocaleDateString("ru-RU");
  ctx.fillStyle=chartText;ctx.textBaseline="top";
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
    const cheapest=product.offers.filter(o=>o.price!==null).sort((a,b)=>Number(a.price)-Number(b.price))[0];
    const current=historySelection.get(product.id);
    const selected=grouped.has(current)?current:grouped.has(cheapest?.id)?cheapest.id:grouped.keys().next().value;
    selector.value=String(selected);
    label.append(selector);head.append(label);
    const container=el("div","history-content");panel.replaceChildren(head,container);
    function change(){const id=Number(selector.value);historySelection.set(product.id,id);showHistoryRecords(container,grouped.get(id));}
    selector.addEventListener("change",change);change();
  } catch(error) {
    if(panel.isConnected && !panel.hidden)panel.replaceChildren(el("p","form-error",userMessage(error)));
  }
}

async function loadComments(product,panel){
  const list=el("div","comments-list");
  const heading=el("h4","","Комментарии");
  const controls=el("div","comments-heading");controls.append(heading);
  const error=el("p","form-error");error.hidden=true;
  const more=button("Показать ещё",async()=>{await next();},"outline");
  let offset=0;
  let loading=false;
  async function next(){
    if(loading)return;
    loading=true;more.disabled=true;
    try{
      const rows=await api("/products/"+product.id+"/comments?limit=30&offset="+offset);
      if(!panel.isConnected||panel.hidden)return;
      if(!offset&&!rows.length)list.append(el("p","no-offers","Комментариев пока нет."));
      for(const comment of rows){
        const item=el("article","comment");
        const meta=el("div","comment-meta");
        meta.append(el("strong","",comment.author_name),el("span","comment-handle","@"+comment.author_username),
                    el("time","",dateTime(comment.created_at)+(comment.edited_at?" · изменён":"")));
        const actions=el("div","comment-actions");
        const path="/products/"+product.id+"/comments/"+comment.id;
        if(comment.can_edit)actions.append(button("Изменить",()=>{
          const body=field({label:"Комментарий",multiline:true,required:true,maxLength:1000,value:comment.body});
          beginForm("Изменить комментарий",[body.wrapper],async()=>{
            await api(path,"PUT",{body:body.input.value});
          });
        },"quiet"));
        if(comment.can_delete)actions.append(button("Удалить",()=>askDelete(path,"Удалить комментарий?","Комментарий будет удалён без возможности восстановления."),"quiet danger"));
        item.append(meta,el("p","comment-text",comment.body),actions);
        list.append(item);
      }
      offset+=rows.length;more.hidden=rows.length<30;
    }catch(e){error.hidden=false;error.textContent=userMessage(e);}
    finally{loading=false;more.disabled=false;}
  }
  panel.replaceChildren(controls);
  if(product.can_comment){
    const form=el("form","comment-form");
    const body=field({label:"Оставить комментарий",multiline:true,required:true,maxLength:1000,
      placeholder:"Напиши совет, вопрос или уточнение…",value:commentDrafts.get(product.id)||""});
    const submit=el("button","button red","Отправить");submit.type="submit";
    body.input.addEventListener("input",()=>commentDrafts.set(product.id,body.input.value));
    form.append(body.wrapper,submit);
    form.addEventListener("submit",async e=>{
      e.preventDefault();if(submit.disabled)return;
      submit.disabled=true;error.hidden=true;
      try{
        await api("/products/"+product.id+"/comments","POST",{body:body.input.value});
        commentDrafts.delete(product.id);await load();
      }catch(e){error.hidden=false;error.textContent=userMessage(e);}
      finally{submit.disabled=false;}
    });
    panel.append(form);
  }else if(!user&&!product.archived_at){
    const hint=el("div","comment-login");
    hint.append(el("span","","Войди, чтобы оставить комментарий."),button("Войти",()=>authForm(false),"outline"));
    panel.append(hint);
  }
  panel.append(error,list,more);
  more.hidden=true;
  await next();
}

function copiedLink(id){
  const link=el("a","button action-secondary copied-link","✓ В моём вишлисте");
  link.href="/wish/"+id;
  link.title="Открыть добавленное желание";
  link.setAttribute("aria-label","Открыть добавленное желание в моём вишлисте");
  return link;
}
function copyAction(product){
  if(product.copied_product_id)return copiedLink(product.copied_product_id);
  const control=button("＋ В мой вишлист",async()=>{
    if(!user){authForm(false);return;}
    const copied=await api("/products/"+product.id+"/copy","POST");
    product.copied_product_id=copied.id;
    if(control.isConnected){
      const link=copiedLink(copied.id);
      control.replaceWith(link);
      link.focus();
    }
  },"action-primary copy-action");
  control.title=user?"Создать независимую копию желания в своём вишлисте":"Войди, чтобы добавить желание к себе";
  return control;
}

function renderProduct(product) {
  const archived=Boolean(product.archived_at);
  const card = el("article", "product"+(archived?" archived":""));
  card.dataset.productId=String(product.id);
  const top = el("div", "product-top");
  const info = el("div", "product-info");
  const titleRow=el("div","title-row");
  titleRow.append(el("h3", "", product.name),el("span","priority-chip priority-"+product.priority,priorityNames[product.priority]||priorityNames.normal));
  info.append(titleRow);
  if (product.description) info.append(el("p", "description", product.description));
  if (archived) {
    info.append(el("p","archived-meta",(product.archive_kind==="deferred"?"В архиве с ":"Исполнено: ")+new Date(product.archived_at).toLocaleDateString("ru-RU")+
      (product.completed_price!==null?" · Стоимость: "+money(product.completed_price):"")));
  }
  const controls = el("div", "product-controls");
  const addOffer=product.can_edit_offers?button("＋ Предложение",()=>offerForm(product),"product-add-offer "+(product.can_manage?"action-primary":"action-secondary")):null;
  if(product.can_manage) controls.append(
    button("Изменить", () => productForm(product), "action-secondary"),
    ...(archived?[button("Восстановить",async()=>{await api("/products/"+product.id+"/restore","POST");await load();},"action-primary")]:[
      button("Исполнено",()=>archiveForm(product),"action-secondary"),
      button("В архив",()=>deferForm(product),"action-secondary")
    ]),
  );
  if(product.can_share) controls.append(button("Поделиться",()=>shareProduct(product),"action-secondary"));
  if(!archived&&!product.can_manage&&(product.can_copy||!user))controls.append(copyAction(product));
  if(product.reservation_status==="free") controls.append(button("Тайно зарезервировать",()=>{
    beginForm("Тайное резервирование",[
      el("p","","Хочешь подготовить подарок «"+product.name+"»?"),
      el("p","upload-help","Владелец не увидит ни резерв, ни твоё имя. Другие авторизованные посетители увидят, что подарок уже занят. Это не покупка и не оплата."),
      el("p","upload-help","Снять резерв можно в любой момент в разделе «Мои резервы».")
    ],async()=>{await api("/products/"+product.id+"/reserve","POST");},null,"Зарезервировать");
  },"action-secondary reserve-button"));
  if(product.reservation_status==="mine") controls.append(button("Снять мой резерв",async()=>{await api("/products/"+product.id+"/reserve","DELETE");await load();},"action-secondary reserve-button"));
  if(product.reservation_status==="reserved") info.append(el("p","reserved-label","Подарок уже зарезервирован"));
  if(product.reservation_status==="mine") info.append(el("p","reserved-label","Твой тайный резерв"));
  if(!user && !product.can_manage && !archived) controls.append(button("Войти, чтобы зарезервировать",()=>authForm(false),"action-secondary"));
  if(!product.can_edit_offers && !archived && !user) info.append(el("p","upload-help","Для редактирования предложений требуется вход."));

  const commentsToggle=el("button","button comments-toggle");
  commentsToggle.append(el("span","","Комментарии ("+product.comment_count+")"),el("span","chevron"));
  commentsToggle.type="button";commentsToggle.setAttribute("aria-controls","comments-"+product.id);
  if(product.can_manage) controls.append(
    button("Удалить", () => askDelete("/products/" + product.id,"Удалить товар?","Товар «" + product.name + "» будет удалён вместе со всеми предложениями, фотографией и историей цен."), "action-danger"));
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
  priceArea.append(priceBlock);
  if(addOffer)priceArea.append(addOffer);
  const staleCount = product.offers.filter(o => o.is_stale).length;
  if (staleCount && !archived) priceArea.append(el("span","stale-summary-chip",staleCount + " " + plural(staleCount,["цена требует","цены требуют","цен требуют"]) + " проверки"));
  top.append(picture(product.image_url,product.name),info,priceArea);

  const footer=el("div","product-footer");
  const disclosures=el("div","product-disclosures");
  disclosures.append(toggle,historyToggle,commentsToggle);
  footer.append(disclosures);
  if(controls.children.length)footer.append(controls);
  const panel = el("section","offers-panel");
  panel.id = "offers-" + product.id;
  panel.setAttribute("aria-label","Предложения: " + product.name);
  const offers = [...product.offers].sort((a,b) => (a.price===null)-(b.price===null) || Number(a.price)-Number(b.price));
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
  const commentsPanel=el("section","comments-panel");
  commentsPanel.id="comments-"+product.id;
  commentsPanel.setAttribute("aria-label","Комментарии: "+product.name);
  function updateComments(){
    const open=commentsExpanded.has(product.id);
    commentsPanel.hidden=!open;commentsToggle.setAttribute("aria-expanded",String(open));
    if(open&&commentsPanel.isConnected)loadComments(product,commentsPanel);
  }
  commentsToggle.addEventListener("click",()=>{
    if(commentsExpanded.has(product.id))commentsExpanded.delete(product.id);else commentsExpanded.add(product.id);
    updateComments();
  });
  card.append(top,footer,panel,historyPanel,commentsPanel);
  commentsPanel.hidden=!commentsExpanded.has(product.id);
  commentsToggle.setAttribute("aria-expanded",String(!commentsPanel.hidden));
  if(!commentsPanel.hidden)requestAnimationFrame(()=>{if(commentsPanel.isConnected)loadComments(product,commentsPanel);});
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
  $("active-count").textContent=summary.active_count;
  $("archive-count").textContent=summary.archived_count;
  $("deferred-count").textContent=summary.deferred_count;
  const market=$("market-filter"), selected=market.value;
  for(const opt of [...market.options])if(opt.dataset.domain==="true")opt.remove();
  for(const domain of summary.marketplaces||[]){
    if([...market.options].some(o=>o.value===domain))continue;
    const opt=el("option","",domain);opt.value=domain;opt.dataset.domain="true";market.append(opt);
  }
  if(selected&&!([...market.options].some(o=>o.value===selected))){
    const opt=el("option","",selected);opt.value=selected;opt.dataset.domain="true";market.append(opt);
  }
  market.value=selected;
  $("wishlist-total").textContent=money(summary.total_price);
  $("priced-caption").textContent="По лучшим ценам · "+summary.priced_count+" из "+summary.active_count+" товаров с ценой";
}
function hasFilters() {
  return $("search").value.trim()||$("priority-filter").value||$("market-filter").value||$("min-price").value||$("max-price").value||$("stale-filter").value;
}
function manualMode(){
  return ownsList&&!detailId&&view==="active"&&activeSort==="manual"&&!freezingOrder&&!hasFilters();
}
function updateManualHint(){
  const show=ownsList&&!detailId&&view==="active"&&$("sort").value==="manual";
  $("manual-hint").hidden=!show;
  $("manual-hint").textContent=hasFilters()?"Для изменения порядка сбрось поиск и фильтры.":"Перетаскивай желания за ⠿ или используй стрелки. Порядок сохраняется автоматически.";
}
function orderIds(){return [...root.querySelectorAll(":scope > .product")].map(e=>Number(e.dataset.productId));}
async function saveManualOrder(ids){
  if(savingOrder||!manualMode())return;
  const previous=orderIds();
  if(ids.join(",")===previous.join(","))return;
  savingOrder=true;$("sort").disabled=true;root.classList.add("order-saving");
  try{await api("/products/order","PUT",{product_ids:ids});await load();}
  catch(error){await load();notify(userMessage(error));}
  finally{savingOrder=false;$("sort").disabled=false;root.classList.remove("order-saving");}
}
function moveBy(id,delta){
  const ids=orderIds(), index=ids.indexOf(id), next=index+delta;
  if(index<0||next<0||next>=ids.length)return;
  [ids[index],ids[next]]=[ids[next],ids[index]];
  return saveManualOrder(ids);
}
function reorderBar(card,product,index,total){
  const bar=el("div","reorder-bar");
  const grip=el("button","drag-grip");
  grip.type="button";grip.title="Перетащить желание";grip.setAttribute("aria-label","Перетащить "+product.name);
  grip.append(el("span","","⠿"),el("span","","Перетащить"));
  const up=button("↑",()=>moveBy(product.id,-1),"quiet order-arrow");
  const down=button("↓",()=>moveBy(product.id,1),"quiet order-arrow");
  up.disabled=index===0;down.disabled=index===total-1;
  up.setAttribute("aria-label","Переместить выше: "+product.name);
  down.setAttribute("aria-label","Переместить ниже: "+product.name);
  grip.addEventListener("pointerdown",e=>{
    if(savingOrder||!manualMode()||e.button!==0)return;
    e.preventDefault();grip.setPointerCapture(e.pointerId);
    const startX=e.clientX,startY=e.clientY;
    let x=startX,y=startY,target=null,after=false,moved=false,raf=0;
    const clearTarget=()=>{if(target){target.classList.remove("drop-before","drop-after");target=null;}};
    function locate(){
      const candidate=document.elementFromPoint(x,y)?.closest(".product");
      clearTarget();
      if(candidate&&candidate!==card&&candidate.parentElement===root){
        target=candidate;
        const rect=target.getBoundingClientRect();after=y>(rect.top+rect.bottom)/2;
        target.classList.add(after?"drop-after":"drop-before");
      }
    }
    function scroll(){
      if(!moved)return;
      if(y<65)window.scrollBy(0,-12);else if(y>innerHeight-65)window.scrollBy(0,12);
      locate();raf=requestAnimationFrame(scroll);
    }
    function move(event){
      x=event.clientX;y=event.clientY;
      if(!moved&&Math.hypot(x-startX,y-startY)>5){moved=true;card.classList.add("dragging");scroll();}
      if(moved)locate();
    }
    function stop(event){
      grip.removeEventListener("pointermove",move);grip.removeEventListener("pointerup",stop);
      grip.removeEventListener("pointercancel",stop);grip.removeEventListener("lostpointercapture",stop);
      cancelAnimationFrame(raf);
      const targetId=target&&Number(target.dataset.productId), insertAfter=after;
      clearTarget();card.classList.remove("dragging");
      if(grip.hasPointerCapture(e.pointerId))grip.releasePointerCapture(e.pointerId);
      if(event.type==="pointerup"&&moved&&targetId&&manualMode()){
        const ids=orderIds().filter(id=>id!==product.id);
        const index=ids.indexOf(targetId);
        if(index!==-1){ids.splice(index+(insertAfter?1:0),0,product.id);saveManualOrder(ids);}
      }
    }
    grip.addEventListener("pointermove",move);grip.addEventListener("pointerup",stop);
    grip.addEventListener("pointercancel",stop);grip.addEventListener("lostpointercapture",stop);
  });
  const arrows=el("div","order-arrows");arrows.append(up,down);
  bar.append(grip,arrows);card.querySelector(".product-footer").append(bar);
}

function render(products) {
  renderedView=view;renderedSort=detailId?null:$("sort").value;
  stopChart(root);
  root.replaceChildren();
  updateManualHint();
  if (!products.length) {
    const empty = el("div", "empty");
    if(detailId){empty.append(el("h3","","Желание не найдено"),el("p","","Возможно, товар был удалён."));}
    else if(hasFilters())empty.append(el("h3","","Ничего не найдено"),el("p","","Попробуй изменить поиск или фильтры."),button("Сбросить фильтры",resetFilters,"outline"));
    else if(view==="archived")empty.append(el("h3","","Пока нет исполненных желаний"));
    else if(view==="deferred")empty.append(el("h3","","Архив пока пуст"),el("p","","Сюда можно временно отложить желания."));
    else {empty.append(el("h3", "", "Вишлист пока пуст"));if(ownsList)empty.append(el("p","","Добавь первый товар, ссылки и цены."),button("＋ Добавить товар", () => productForm(), "red"));}
    root.append(empty);
  } else products.forEach((product,index)=>{
    const card=renderProduct(product);
    if(manualMode()&&products.length>1&&product.can_manage)reorderBar(card,product,index,products.length);
    root.append(card);
  });
}
function resetFilters() {
  for(const id of ["search","priority-filter","market-filter","min-price","max-price"])$(id).value="";
  $("stale-filter").value="";
  for(const id of ["min-price","max-price"])priceValidation($(id));
  load();
}
function switchView(next) {
  if(view===next)return;
  view=next;
  expanded.clear();
  $("active-tab").classList.toggle("active",view==="active");
  $("archive-tab").classList.toggle("active",view==="archived");
  $("deferred-tab").classList.toggle("active",view==="deferred");
  $("active-tab").setAttribute("aria-pressed",String(view==="active"));
  $("archive-tab").setAttribute("aria-pressed",String(view==="archived"));
  $("deferred-tab").setAttribute("aria-pressed",String(view==="deferred"));
  $("archive-sort").hidden=view==="active";
  $("manual-sort").hidden=view!=="active";
  $("sort").value=view==="active"?activeSort:"archived_newest";
  resetFilters();
}
function filtersQuery(){
  const query=new URLSearchParams({status:view,sort:$("sort").value});
  for(const [id,name] of [["search","q"],["priority-filter","priority"],["market-filter","marketplace"],["min-price","min_price"],["max-price","max_price"],["stale-filter","freshness"]]){
    const value=$(id).value.trim();
    if(value)query.set(name,value);
  }
  const count=["priority-filter","market-filter","min-price","max-price","stale-filter"].filter(id=>$(id).value!=="").length;
  $("filter-count").hidden=!count;
  $("filter-count").textContent=count;
  for(const id of ["min-price","max-price"]){
    const message=priceValidation($(id));
    if(message)throw new UserFacingError(message);
  }
  const min=$("min-price"),max=$("max-price");
  if(min.value!==""&&max.value!==""&&min.valueAsNumber>max.valueAsNumber)
    throw new UserFacingError("Минимальная цена не может быть выше максимальной.");
  return query;
}
function syncSubscriptionButtons(){
  const show=!!profile?.username&&(!user||profile.username!==user.username);
  const subscribed=!!profile?.subscription_id;
  for(const name of ["subscribe-list","subscribe-detail"]){
    const control=$(name);
    control.hidden=!show||(name==="subscribe-list"?!!detailId:!detailId);
    control.textContent=subscribed?"Убрать из сохранённых":"Сохранить вишлист";
    control.className="button subscription-toggle "+(name==="subscribe-detail"?"detail-subscribe ":"")+
      (subscribed?(name==="subscribe-detail"?"outline":"nav-button"):"gold");
    control.setAttribute("aria-label",subscribed?"Убрать вишлист из сохранённых":"Сохранить вишлист");
    control.title=subscribed?"Убрать вишлист из сохранённых":"Добавить в сохранённые вишлисты";
    control.setAttribute("aria-pressed",String(subscribed));
  }
}
async function toggleSubscription(event){
  const control=event.currentTarget;
  if(!user){authForm(false);return;}
  if(!profile||profile.username===user.username||control.disabled)return;
  const target=profile.username, previous=profile.subscription_id;
  control.disabled=true;
  try{
    let next=null;
    if(previous)await api("/subscriptions/"+previous,"DELETE");
    else next=(await api("/profile/"+encodeURIComponent(target)+"/subscribe","POST")).id;
    if(profile?.username===target){profile.subscription_id=next;syncSubscriptionButtons();}
    notify();
  }catch(error){
    if(error.status===404||error.status===401)await load();
    notify(userMessage(error));
  }finally{control.disabled=false;}
}
async function load() {
  if (!ready || freezingOrder || !ensureActivePage()) return;
  const id = ++loadId;
  notify();
  try {
    if(detailId){
      const product=await api("/products/"+detailId);
      const currentProfile=product.can_manage?user:await api("/profile/"+encodeURIComponent(product.owner_username));
      if(id!==loadId||!ensureActivePage())return;
      profile=currentProfile;syncSubscriptionButtons();
      document.title=product.name+" — WishTrack";
      $("back-to-list").href="/u/"+encodeURIComponent(product.owner_username);
      render([product]);
    } else {
      const [products,summary,currentProfile]=await Promise.all([api("/products?"+ownerQuery(filtersQuery())),api("/summary?"+ownerQuery()),
        profileUsername?api("/profile/"+encodeURIComponent(profileUsername)):Promise.resolve(user)]);
      if(id!==loadId||!ensureActivePage())return;
      // Новые позиции без ранга в ручном режиме закрепляем в конце,
      // чтобы даже после удаления старых товаров их порядок сохранился.
      if(ownsList&&view==="active"&&activeSort==="manual"&&products.some(p=>p.manual_position===null)){
        await api("/products/order/freeze","POST",{sort:"manual",only_if_unordered:true});
        if(id!==loadId||!ensureActivePage())return;
      }
      profile=currentProfile;syncSubscriptionButtons();renderProfile();
      renderSummary(summary);render(products);
    }
  } catch (error) {
    if (id !== loadId || !ensureActivePage()) return;
    if(error.status===401)void recheckSession({refreshList:false});
    if(detailId){profile=null;syncSubscriptionButtons();render([]);notify(userMessage(error));}
    else{
      if(error.status===401||error.status===404){profile=null;syncSubscriptionButtons();root.replaceChildren();$("hero").hidden=true;$("list-controls").hidden=true;$("owner-tools").hidden=true;}
      notify(userMessage(error));
    }
  }
}
function scheduleLoad(){++loadId;clearTimeout(searchTimer);searchTimer=setTimeout(load,220);}
if(detailId){
  $("hero").hidden=true;$("list-controls").hidden=true;$("shared-header").hidden=false;
}else{
  $("add-product").addEventListener("click", () => productForm());
  $("active-tab").addEventListener("click",()=>switchView("active"));
  $("archive-tab").addEventListener("click",()=>switchView("archived"));
  $("deferred-tab").addEventListener("click",()=>switchView("deferred"));
  $("reset-filters").addEventListener("click",resetFilters);
  for(const id of ["min-price","max-price"])configurePrice($(id));
  for(const id of ["search","min-price","max-price"])$(id).addEventListener("input",scheduleLoad);
  for(const id of ["priority-filter","market-filter","stale-filter"])$(id).addEventListener("change",load);
  $("sort").addEventListener("change",async()=>{
    const control=$("sort");
    if(view!=="active"){load();return;}
    const next=control.value,previous=activeSort;
    if(next==="manual"&&previous!=="manual"&&ownsList){
      // Запоминаем именно тот список, который уже успел увидеть пользователь.
      const visible=renderedView==="active"&&renderedSort===previous?orderIds():[];
      ++loadId;clearTimeout(searchTimer);
      freezingOrder=true;control.disabled=true;
      let error=null;
      try{
        await api("/products/order/freeze","POST",{sort:previous,visible_ids:visible});
        activeSort="manual";
      }catch(e){error=e;}
      finally{
        freezingOrder=false;control.disabled=false;
        if(view==="active")control.value=activeSort;
        await load();
        if(error)notify(userMessage(error));
      }
    }else{
      activeSort=next;
      await load();
    }
  });
}
function authForm(register) {
  const username=field({label:"Логин",required:true,maxLength:32,placeholder:"Например, dasha"});
  username.input.autocomplete="username";
  if(register){username.input.pattern="[A-Za-z0-9_]{3,32}";username.input.title="От 3 до 32 латинских букв, цифр или подчёркиваний";}
  const name=field({label:"Имя",required:true,maxLength:80,placeholder:"Дарья"});
  if(register)name.input.autocomplete="name";
  const pass=field({label:register?"Пароль (от 10 символов)":"Пароль",type:"password",required:true,maxLength:128});
  pass.input.autocomplete=register?"new-password":"current-password";
  if(register)pass.input.minLength=10;
  const repeat=field({label:"Повторите пароль",type:"password",required:true,maxLength:128});
  repeat.input.autocomplete="new-password";
  const nodes=[username.wrapper,...(register?[name.wrapper]:[]),pass.wrapper,...(register?[repeat.wrapper]:[])];
  if(telegramEnabled && !setupRequired){
    nodes.push(button("Telegram",()=>{dialog.close();return startTelegram("login");},"telegram-button auth-telegram"));
    if(!register)nodes.push(el("p","upload-help","Забыли пароль? Войдите через привязанный Telegram и установите новый пароль в настройках."));
  }
  beginForm(register?"Создать аккаунт":"Вход",nodes,async()=>{
    if(register && pass.input.value!==repeat.input.value)throw new UserFacingError("Пароли не совпадают");
    await api("/auth/"+(register?"register":"login"),"POST",{username:username.input.value,password:pass.input.value,...(register?{display_name:name.input.value}:{})});
    reloadCurrentPage();
  },null,register?"Зарегистрироваться":"Войти",true);
}
function showPanel(title,nodes,telegramStyle=false) {
  if(!ensureActivePage())return;
  panelDialog.classList.toggle("telegram-dialog",telegramStyle);
  $("panel-title").textContent=title;
  $("panel-content").replaceChildren(...nodes);
  if(!panelDialog.open)panelDialog.showModal();
}
$("close-panel").addEventListener("click",()=>{if(!telegramFlow?.submitting)panelDialog.close();});
panelDialog.addEventListener("cancel",event=>{if(telegramFlow?.submitting)event.preventDefault();});
function closeTelegramRedirect(flow){
  const popup=flow.redirectWindow;
  flow.redirectWindow=null;
  try{if(popup&&!popup.closed)popup.close();}catch{/* Браузер может разорвать связь между вкладками. */}
}
function stopTelegramTimers(flow){
  clearTimeout(flow.timer);
  clearInterval(flow.clock);
  flow.timer=null;flow.clock=null;
  closeTelegramRedirect(flow);
}
panelDialog.addEventListener("close",()=>{
  const flow=telegramFlow;
  if(!flow)return;
  telegramFlow=null;
  stopTelegramTimers(flow);
  flow.clearPassword?.();
  if(flow.id && !flow.finished)api("/auth/telegram/cancel","POST",{id:flow.id}).catch(()=>{});
});
function telegramField(options,id){
  const result=field(options);
  const group=el("div","telegram-field");
  const error=el("p","telegram-field-error");
  error.id=id;error.hidden=true;error.setAttribute("role","alert");
  result.input.setAttribute("aria-describedby",id);
  group.append(result.wrapper,error);
  function show(message){
    error.textContent=message;
    error.hidden=!message;
    if(message)result.input.setAttribute("aria-invalid","true");
    else result.input.removeAttribute("aria-invalid");
  }
  result.input.addEventListener("input",()=>show(""));
  return {...result,group,show};
}
async function startTelegram(mode){
  if(telegramFlow)return;
  const flow={id:null,timer:null,clock:null,deadline:0,finished:false,ended:false,submitting:false,redirectWindow:null};
  telegramFlow=flow;
  const passwordMode=mode==="password";
  const title=passwordMode?(hasPassword?"Изменить пароль":"Установить пароль"):mode==="link"?"Привязать Telegram":"Вход через Telegram";
  const progress=el("p","telegram-status","Создаём одноразовый запрос…");
  progress.setAttribute("role","status");
  showPanel(title,[progress],true);
  const active=()=>!navigatingAway && telegramFlow===flow && panelDialog.open;
  try{
    const req=await api("/auth/telegram/start","POST",{mode});
    flow.id=req.id;
    if(!active()){api("/auth/telegram/cancel","POST",{id:flow.id}).catch(()=>{});return;}
    const code=el("div","telegram-code");
    code.append(el("span","","Код проверки"),el("strong","",req.code));
    const explanation=el("p","",passwordMode
      ?"Для установки или смены пароля подтвердите запрос именно в привязанном Telegram. Сравните код на сайте и в боте, затем вернитесь сюда."
      :"Откройте бота, нажмите «Start» или «Запустить», сравните код и подтвердите запрос в Telegram. Затем вернитесь сюда.");
    const linkHint=el("p","upload-help","Уже есть аккаунт? Сначала войдите по паролю и привяжите Telegram в настройках, чтобы сохранить свой вишлист.");
    linkHint.hidden=mode!=="login";
    const link=el("a","button telegram-button telegram-link","Открыть Telegram");
    // tg:// открывает установленное приложение без отдельной страницы t.me.
    const botUrl=new URL(req.bot_url);
    link.href="tg://resolve?domain="+encodeURIComponent(botUrl.pathname.slice(1))+
      "&start="+encodeURIComponent(botUrl.searchParams.get("start")||"");
    const webLink=el("a","telegram-web-link","Не открылось? Перейти через веб-ссылку");
    webLink.href=req.bot_url;webLink.target="_blank";webLink.rel="noopener noreferrer";
    webLink.addEventListener("click",event=>{
      if(event.button!==0||event.ctrlKey||event.metaKey||event.shiftKey||event.altKey)return;
      // Открываем вкладку прямо из клика пользователя. Сохраняем только её
      // дескриптор; внешней странице не даём доступ к исходной вкладке.
      closeTelegramRedirect(flow);
      let popup;
      try{
        popup=window.open("about:blank","_blank");
        if(!popup)return;
        popup.opener=null;
        popup.location.replace(webLink.href);
        flow.redirectWindow=popup;
        event.preventDefault();
      }catch{try{popup?.close();}catch{}}
    });
    const identity=el("div","telegram-identity");
    identity.hidden=true;
    const passwordForm=el("form","telegram-password-form");
    passwordForm.hidden=true;passwordForm.autocomplete="on";passwordForm.noValidate=true;
    const pass=telegramField({label:"Новый пароль (от 10 символов)",name:"new-password",type:"password",required:true,maxLength:128},"telegram-password-error");
    const repeat=telegramField({label:"Повторите пароль",name:"confirm-password",type:"password",required:true,maxLength:128},"telegram-repeat-error");
    pass.input.minLength=10;pass.input.autocomplete=repeat.input.autocomplete="new-password";
    pass.input.addEventListener("blur",()=>{if(pass.input.value&&pass.input.value.length<10)pass.show("Пароль должен содержать не менее 10 символов.");});
    repeat.input.addEventListener("blur",()=>{if(repeat.input.value&&repeat.input.value!==pass.input.value)repeat.show("Пароли не совпадают.");});
    const passwordHelp=el("p","upload-help","Логин: @"+(user?.username||"")+". После сохранения другие сеансы завершатся.");
    if(passwordMode)passwordForm.append(passwordHelp,pass.group,repeat.group);
    flow.clearPassword=()=>{pass.input.value="";repeat.input.value="";pass.show("");repeat.show("");};
    const alias=telegramField({label:"Логин WishTrack",name:"username",required:true,maxLength:32},"telegram-username-error");
    alias.input.autocomplete="username";
    alias.input.pattern="[A-Za-z0-9_]{3,32}";
    alias.input.autocapitalize="off";alias.input.spellcheck=false;
    const aliasHelp=el("p","upload-help");
    const aliasSection=el("div","telegram-alias-section");
    aliasSection.hidden=true;aliasSection.append(aliasHelp,alias.group);
    let newAccount=false;
    const countdown=el("div","telegram-countdown");
    const time=el("strong","telegram-time");
    time.setAttribute("role","timer");
    time.setAttribute("aria-label","Оставшееся время");
    time.setAttribute("aria-live","off");
    countdown.append(el("span","","Осталось времени"),time);
    const retry=button("Создать новый запрос",async()=>{
      if(!active())return;
      telegramFlow=null;stopTelegramTimers(flow);
      if(flow.id&&!flow.finished)await api("/auth/telegram/cancel","POST",{id:flow.id}).catch(()=>{});
      if(!navigatingAway&&panelDialog.open&&!telegramFlow)await startTelegram(mode);
    },"outline");
    retry.hidden=true;
    function hideVerification(){
      explanation.hidden=true;linkHint.hidden=true;code.hidden=true;link.hidden=true;webLink.hidden=true;
      closeTelegramRedirect(flow);
    }
    function endFlow(message){
      flow.ended=true;
      stopTelegramTimers(flow);
      progress.textContent=message;
      progress.classList.add("telegram-request-error");
      countdown.hidden=true;
      hideVerification();
      finish.hidden=true;
      identity.hidden=true;
      passwordForm.hidden=true;
      aliasSection.hidden=true;
      retry.hidden=false;
      flow.clearPassword();
    }
    function tick(){
      if(!active()||flow.ended||flow.submitting)return;
      const seconds=Math.max(0,Math.ceil((flow.deadline-performance.now())/1000));
      const formatted=String(Math.floor(seconds/60)).padStart(2,"0")+":"+String(seconds%60).padStart(2,"0");
      if(time.textContent!==formatted)time.textContent=formatted;
      if(seconds===0)endFlow("Время истекло. Создайте новый запрос.");
    }
    const finish=button(passwordMode?"Сохранить пароль":mode==="link"?"Привязать аккаунт":"Продолжить вход",async()=>{
      if(flow.ended||flow.submitting)return;
      if(passwordMode){
        if(pass.input.value.length<10){pass.show("Пароль должен содержать не менее 10 символов.");pass.input.focus();return;}
        if(pass.input.value!==repeat.input.value){repeat.show("Пароли не совпадают.");repeat.input.focus();return;}
      }
      if(newAccount&&!/^[A-Za-z0-9_]{3,32}$/.test(alias.input.value.trim())){
        alias.show("От 3 до 32 латинских букв, цифр или подчёркиваний.");alias.input.focus();return;
      }
      flow.submitting=true;$("close-panel").disabled=true;
      try{
        const body={id:flow.id};
        if(passwordMode)body.password=pass.input.value;
        if(newAccount)body.username=alias.input.value.trim();
        await api("/auth/telegram/finish","POST",body);
        if(!active())return;
        flow.finished=true;stopTelegramTimers(flow);flow.clearPassword();
        if(passwordMode){
          hasPassword=true;
          telegramFlow=null;
          showPanel("Пароль сохранён",[el("p","","Теперь можно входить с логином @"+user.username+" и новым паролем."),button("Готово",()=>{panelDialog.close();},"gold")]);
        }else reloadCurrentPage();
      }catch(error){
        if(active()&&!flow.ended){
          if(error.status===403||error.status===404)endFlow(userMessage(error));
          else if(newAccount&&error.status===409&&/логин.*занят/i.test(userMessage(error))){alias.show(userMessage(error));alias.input.focus();}
          else if(newAccount&&error.status===422){alias.show(userMessage(error));alias.input.focus();}
          else if(passwordMode&&error.status===422){pass.show(userMessage(error));pass.input.focus();}
          else{progress.textContent=userMessage(error);progress.classList.add("telegram-request-error");}
        }
      }
      finally{flow.submitting=false;$("close-panel").disabled=false;}
    },"red telegram-finish");
    finish.hidden=true;
    passwordForm.addEventListener("submit",event=>{event.preventDefault();if(!finish.hidden&&!finish.disabled)finish.click();});
    if(passwordMode){
      passwordForm.append(finish);
      passwordForm.addEventListener("keydown",event=>{
        if(event.key==="Enter"&&event.target.matches("input")&&!event.isComposing){
          event.preventDefault();if(!finish.disabled&&!finish.hidden)finish.click();
        }
      });
    }
    alias.input.addEventListener("keydown",event=>{
      if(event.key==="Enter"&&!event.isComposing){event.preventDefault();if(!finish.disabled&&!finish.hidden)finish.click();}
    });
    progress.textContent="Ожидаем подтверждение…";
    $("panel-content").replaceChildren(explanation,linkHint,code,link,webLink,countdown,progress,identity,aliasSection,passwordMode?passwordForm:finish,retry);
    flow.deadline=performance.now()+req.expires_in*1000;
    tick();
    if(!flow.ended)flow.clock=setInterval(tick,1000);
    async function poll(){
      if(!active()||flow.ended)return;
      try{
        const result=await api("/auth/telegram/status","POST",{id:flow.id});
        if(!active()||flow.ended)return;
        if(result.status==="wrong_user"){endFlow(result.message||"Подтвердите запрос в привязанном Telegram.");return;}
        if(result.status==="cancelled"){endFlow("Запрос отменён в Telegram. Создайте новый запрос.");return;}
        const remaining=Math.ceil((flow.deadline-performance.now())/1000);
        if(remaining-result.expires_in>2){
          flow.deadline=performance.now()+result.expires_in*1000;
          tick();
          if(flow.ended)return;
        }
        if(result.expires_in<=0){endFlow("Время истекло. Создайте новый запрос.");return;}
        if(result.status==="confirmed"){
          hideVerification();
          newAccount=mode==="login"&&result.new_account===true;
          progress.textContent=passwordMode?"Telegram подтвердил запрос. Введите новый пароль."
            :newAccount?"Telegram подтвердил запрос. Выберите логин WishTrack."
            :"Telegram подтвердил запрос. Проверьте аккаунт и продолжите.";
          identity.hidden=false;
          identity.replaceChildren(el("strong","",result.name||"Telegram"),el("span","",result.handle?"@"+result.handle:""));
          if(result.account_username)identity.append(el("span","","Логин WishTrack: @"+result.account_username));
          if(newAccount){
            aliasSection.hidden=false;
            aliasHelp.textContent=result.username_conflict
              ?"Логин из Telegram уже занят в WishTrack. Предлагаем свободный вариант — его можно изменить."
              :"Это ваш уникальный логин WishTrack. Он может отличаться от имени в Telegram.";
            alias.input.value=result.suggested_username||"";
            finish.textContent="Создать аккаунт";
          }
          finish.hidden=false;
          if(passwordMode){passwordForm.hidden=false;pass.input.focus();}
          else if(newAccount)alias.input.focus();
        }else{
          flow.timer=setTimeout(poll,1800);
        }
      }catch(error){if(active()&&!flow.ended)endFlow(userMessage(error));}
    }
    await poll();
  }catch(error){if(active()){stopTelegramTimers(flow);progress.textContent=userMessage(error);}}
}
function privacyUi(){
  const labels={public:"Публичный",authenticated:"Только авторизованные посетители",private:"Только я"};
  const status=$("visibility-status");
  status.hidden=!ownsList||user.visibility==="public";
  status.textContent=ownsList?"Доступ: "+(labels[user.visibility]||labels.public):"";
  $("share-list").hidden=ownsList&&user.visibility==="private";
}
function profileForm(){
  dialog.close();
  const name=field({label:"Имя",value:user.display_name,required:true,maxLength:80});
  const username=field({label:"Логин",value:user.username,required:true,maxLength:32});
  username.input.pattern="[A-Za-z0-9_]{3,32}";
  username.input.autocomplete="off";
  const bio=field({label:"О себе",value:user.bio,multiline:true,maxLength:500,placeholder:"Например, люблю книги и необычные подарки"});
  const birthday=field({label:"Дата рождения (необязательно)",value:user.birthday,type:"date",min:"1900-01-01"});
  const today=new Date();birthday.input.max=[today.getFullYear(),String(today.getMonth()+1).padStart(2,"0"),String(today.getDate()).padStart(2,"0")].join("-");
  const shareBirthday=el("input");shareBirthday.type="checkbox";shareBirthday.checked=!!user.show_birthday;
  const birthdayLabel=el("label","filter-check");birthdayLabel.append(shareBirthday,document.createTextNode(" Показывать день и месяц рождения"));
  const photo=imageEditor({image_url:user.avatar_url},"Аватар");
  photo.node.classList.add("avatar-editor");
  beginForm("Редактировать профиль",[photo.node,name.wrapper,username.wrapper,bio.wrapper,birthday.wrapper,birthdayLabel,
    el("p","upload-help","Год рождения виден только тебе. Аватар, описание и опубликованный день рождения доступны тем, кто может видеть твой вишлист."),
    el("p","upload-help","При смене логина изменится ссылка на вишлист; ссылки на отдельные желания и сохранённые вишлисты не пропадут.")
  ],async()=>{
    const oldUsername=user.username;
    const avatar=await photo.value();
    const payload={username:username.input.value,display_name:name.input.value,bio:bio.input.value,
      birthday:birthday.input.value||null,show_birthday:shareBirthday.checked};
    if(avatar!==undefined)payload.avatar_data=avatar;
    user=await api("/auth/profile","PUT",payload);
    if(oldUsername!==user.username&&profileUsername===oldUsername){location.replace("/");return;}
    if(ownsList){profile=user;renderProfile();}
    syncAccountProfile();
  },file=>photo.paste(file));
}
function settingsForm() {
  const profileBlock=el("section","telegram-settings");
  const profileSummary=el("div","settings-profile");
  profileSummary.append(avatarPicture(user),el("p","profile-summary",user.display_name+" · @"+user.username));
  profileBlock.append(el("h3","","Профиль"),profileSummary,button("Редактировать профиль",profileForm,"outline"));
  const visibilityLabel=el("label","","Кто видит вишлист");
  const visibility=document.createElement("select");
  for(const [value,title] of [["public","Все"],["authenticated","Только с аккаунтом"],["private","Только я"]]){
    const option=el("option","",title);option.value=value;visibility.append(option);
  }
  visibility.value=user.visibility||"public";visibilityLabel.append(visibility);
  const label=el("label","setting-option access-offers");
  const check=document.createElement("input");check.type="checkbox";check.checked=user.require_login_for_offers;
  label.append(check,el("span","","Предложения могут менять только авторизованные посетители"));
  // При закрытом доступе или обязательном входе гости не могут менять
  // предложения независимо от этой настройки. Сохраняем её для публичного режима.
  function syncAccessOptions(){label.hidden=visibility.value!=="public";}
  visibility.addEventListener("change",syncAccessOptions);syncAccessOptions();
  const accessBlock=el("section","telegram-settings access-settings");
  accessBlock.append(el("h3","","Доступ к вишлисту"),visibilityLabel,label);
  const nodes=[profileBlock,accessBlock];
  const security=el("section","telegram-settings");
  security.append(el("h3","","Вход и безопасность"),
    el("p","upload-help",hasPassword?"Пароль установлен.":"Пароль не установлен. Сейчас вход доступен через Telegram."),
    el("p","upload-help",telegramLinked?"Telegram привязан.":telegramEnabled?"Привяжите Telegram для восстановления доступа и смены пароля.":"Telegram не настроен."));
  if(telegramEnabled){
    if(telegramLinked)security.append(
      el("p","upload-help","Для установки или смены пароля понадобится подтверждение через привязанный Telegram."),
      button(hasPassword?"Изменить пароль":"Установить пароль",()=>{dialog.close();return startTelegram("password");},"outline"));
    else security.append(button("Привязать Telegram",()=>{dialog.close();return startTelegram("link");},"telegram-button"));
  }else if(telegramLinked)security.append(el("p","upload-help","Для смены пароля нужно запустить Telegram-бота и настроить подключение."));
  nodes.push(security);
  const danger=el("section","account-danger");
  danger.append(el("h3","","Удаление аккаунта"),el("p","upload-help","Все желания, архив и данные аккаунта будут удалены без возможности восстановления."),
                button("Удалить аккаунт",deleteAccountForm,"outline danger"));
  nodes.push(danger);
  beginForm("Настройки",nodes,async()=>{
    user=await api("/settings","PUT",{require_login_for_offers:check.checked,visibility:visibility.value});
    profile=user;privacyUi();
  });
}
function deleteAccountForm(){
  dialog.close();
  const confirmation=field({label:"Для подтверждения введи логин "+user.username+" (без @)",
                            required:true,maxLength:32,placeholder:user.username});
  confirmation.input.autocomplete="off";
  confirmation.input.spellcheck=false;
  beginForm("Удалить аккаунт?",[
    el("p","account-delete-warning","Это действие нельзя отменить. Будут удалены твой вишлист, предложения, цены, изображения, архив, комментарии, журнал действий и резервы. Все сеансы завершатся, а Telegram будет отвязан."),
    el("p","upload-help","При необходимости сначала скачай свой вишлист через «Экспорт». После удаления можно зарегистрироваться заново."),
    confirmation.wrapper
  ],async()=>{
    if(confirmation.input.value!==user.username)throw new UserFacingError("Введи свой логин точно, без @");
    await api("/auth/account","DELETE",{username:confirmation.input.value});
    location.replace("/");
  },null,"Удалить аккаунт");
}
function metric(label,value) {const item=el("div","stat-metric");item.append(el("span","",label),el("strong","",String(value)));return item;}
function barGroup(title, entries) {
  const group=el("section","stat-bars");group.append(el("h3","",title));
  const maximum=Math.max(1,...entries.map(x=>x[1]));
  for(const [name,count] of entries){const row=el("div","stat-bar-row"), track=el("div","stat-track"), fill=el("div","stat-fill");
    fill.style.width=(100*count/maximum)+"%";track.append(fill);row.append(el("span","",name),track,el("strong","",String(count)));group.append(row);}
  return group;
}
async function statsPanel() {
  const stats=await api("/stats");
  const grid=el("div","stats-grid");
  grid.append(metric("Активных желаний",stats.active),metric("Исполнено",stats.completed),metric("Стоимость желаний",money(stats.total_price)),metric("Подарено на сумму",money(stats.spent)));
  const progress=el("section","stat-progress"),track=el("div","stat-track"),fill=el("div","stat-fill");
  fill.style.width=stats.completion_percent+"%";track.append(fill);
  progress.append(el("h3","","Исполнено "+stats.completion_percent+"%"),track,el("p","upload-help","Стоимость учтена у "+stats.known_purchases+" из "+stats.completed+" исполненных желаний."));
  const known=["Ozon","Wildberries","Яндекс Маркет"];
  const shops=known.map(name=>[name,stats.shops[name]||0]);
  shops.push(["Другой магазин",Object.entries(stats.shops).filter(([name])=>!known.includes(name)).reduce((sum,[,count])=>sum+count,0)]);
  showPanel("Статистика",[grid,progress,barGroup("Приоритет активных желаний",Object.entries(stats.priority).map(([k,v])=>[priorityNames[k],v])),barGroup("Предложения по магазинам",shops)]);
}
async function downloadBackup(){
  assertActivePage();
  const response=await fetch("/api/export",{cache:"no-store"});
  if(!response.ok){const body=await response.json().catch(()=>({}));throw new UserFacingError(body.detail||"Не удалось экспортировать");}
  const blob=await response.blob();assertActivePage();
  const link=document.createElement("a");const url=URL.createObjectURL(blob);
  link.href=url;link.download="wishtrack-export.json";link.click();setTimeout(()=>URL.revokeObjectURL(url),2000);
}
function backupPanel(){
  showPanel("Экспорт вишлиста",[
    el("p","","Скачай желания, изображения, предложения, архив и историю цен в JSON-файле."),
    button("Скачать JSON",downloadBackup,"violet")
  ]);
}
async function subscriptionsPanel(){
  const rows=await api("/subscriptions"),list=el("div","activity-list");
  const error=el("p","form-error");error.hidden=true;error.setAttribute("role","alert");
  for(const entry of rows){
    const item=el("article","activity-item subscription-item"),info=el("div","subscription-info");
    if(entry.available){
      const link=el("a","reserved-link",entry.display_name);
      link.href="/u/"+encodeURIComponent(entry.username);
      info.append(link,el("p","activity-detail","@"+entry.username));
    }else{
      info.append(el("strong","","Вишлист недоступен"),el("p","upload-help","Доступ закрыт. Сохранено "+dateTime(entry.created_at)+"."));
    }
    const remove=button("Убрать",async()=>{
      error.hidden=true;
      try{
        await api("/subscriptions/"+entry.id,"DELETE");
        if(profile?.subscription_id===entry.id){profile.subscription_id=null;syncSubscriptionButtons();}
        await subscriptionsPanel();
      }catch(e){error.textContent=userMessage(e);error.hidden=false;}
    },"outline");
    item.append(info,remove);list.append(item);
  }
  if(!rows.length)list.append(el("p","","Пока нет сохранённых вишлистов."),el("p","upload-help","Найди друга или открой его вишлист по ссылке и нажми «Сохранить вишлист»."),button("Найти пользователей",userSearchPanel,"outline"));
  showPanel("Сохранённые вишлисты",[error,list]);
}
async function reservationsPanel(){
  const rows=await api("/reservations"),list=el("div","activity-list");
  const error=el("p","form-error");error.hidden=true;error.setAttribute("role","alert");
  for(const entry of rows){
    const item=el("article","activity-item subscription-item"),info=el("div","subscription-info");
    if(entry.available){
      const link=el("a","reserved-link",entry.name);link.href="/wish/"+entry.product_id;
      info.append(link,el("p","activity-detail","Вишлист @"+entry.owner_username+" · "+dateTime(entry.created_at)));
    }else{
      info.append(el("strong","","Желание недоступно"),el("p","upload-help","Владелец закрыл доступ. Резерв от "+dateTime(entry.created_at)+"."));
    }
    item.append(info,button("Снять резерв",async()=>{
      try{
        await api("/reservations/"+entry.product_id,"DELETE");
        if(panelDialog.open&&list.isConnected)await reservationsPanel();
        await load();
      }catch(e){error.textContent=userMessage(e);error.hidden=false;}
    },"outline"));
    list.append(item);
  }
  if(!rows.length)list.append(el("p","upload-help","У тебя пока нет зарезервированных подарков."));
  showPanel("Мои резервы",[el("p","upload-help","Эти записи видишь только ты. Владельцам вишлистов резервы не показываются."),error,list]);
}
function userSearchPanel(initialQuery=""){
  const query=field({label:"Имя или логин",name:"wishtrack_people_query",type:"search",value:initialQuery,maxLength:80,placeholder:"Например, Дарья или @dasha"});
  const status=el("p","upload-help","Введи имя или логин.");status.setAttribute("aria-live","polite");
  const list=el("div","activity-list user-results");
  let serial=0,timer,offset=0;
  let more=button("Показать ещё",()=>search(true),"outline");more.hidden=true;
  const active=()=>panelDialog.open&&list.isConnected;
  async function search(append=false){
    const value=query.input.value.trim(),id=++serial;
    if(!append){offset=0;list.replaceChildren();}
    more.hidden=true;
    if(!value.replace(/^@/,"").trim()){status.textContent="Введи имя или логин.";return;}
    status.textContent="Поиск…";
    try{
      const params=new URLSearchParams({q:value,limit:"20",offset:String(offset)});
      const rows=await api("/users/search?"+params);
      if(!active()||id!==serial)return;
      for(const entry of rows){
        const link=el("a","activity-item user-search-result");
        link.href="/u/"+encodeURIComponent(entry.username);
        const info=el("div","subscription-info");
        info.append(el("strong","",entry.display_name),el("span","activity-detail","@"+entry.username));
        link.append(avatarPicture(entry),info,el("span","search-arrow","→"));list.append(link);
      }
      offset+=rows.length;
      status.textContent=offset?"Найдено: "+offset+(rows.length===20?" или больше":""):"Пользователи не найдены.";
      more.hidden=rows.length!==20;
    }catch(error){if(active()&&id===serial)status.textContent=userMessage(error);}
  }
  query.input.addEventListener("input",()=>{
    clearTimeout(timer);serial++;offset=0;list.replaceChildren();more.hidden=true;
    status.textContent=!query.input.value.trim().replace(/^@/,"").trim()?"Введи имя или логин.":"Поиск…";
    timer=setTimeout(()=>{if(active())search();},200);
  });
  showPanel("Найти пользователей",[query.wrapper,status,list,more]);
  if(!active())return;
  query.input.focus();
  if(initialQuery.trim())void search();
}
function wirePeopleSuggestions(){
  const formNode=$("find-users-form"),input=$("find-users-query");
  const box=$("find-users-suggestions"),list=$("find-users-options");
  const status=$("find-users-status"),all=$("find-users-all");
  let serial=0,timer=null,items=[],selected=-1;
  const query=()=>input.value.trim();
  function select(index){
    selected=index;
    items.forEach((item,i)=>item.setAttribute("aria-selected",String(i===index)));
    if(index>=0&&items[index]){
      input.setAttribute("aria-activedescendant",items[index].id);
      items[index].scrollIntoView({block:"nearest"});
    }else input.removeAttribute("aria-activedescendant");
  }
  function hide(){
    ++serial;clearTimeout(timer);items=[];selected=-1;list.replaceChildren();
    box.hidden=true;input.setAttribute("aria-expanded","false");input.removeAttribute("aria-activedescendant");
  }
  function open(){
    box.hidden=false;input.setAttribute("aria-expanded","true");
  }
  function update(){
    hide();
    const value=query();
    if(!value.replace(/^@/,"").trim()||document.activeElement!==input)return;
    const id=serial;open();status.textContent="Поиск…";all.hidden=true;
    timer=setTimeout(async()=>{
      try{
        const rows=await api("/users/search?"+new URLSearchParams({q:value,limit:"7"}));
        if(id!==serial||document.activeElement!==input||query()!==value||!ensureActivePage())return;
        status.textContent=rows.length?"":"Пользователи не найдены.";
        status.hidden=rows.length>0;
        const visible=rows.slice(0,6);
        for(const [i,entry] of visible.entries()){
          const link=el("a","people-suggestion");
          link.href="/u/"+encodeURIComponent(entry.username);
          link.id="people-option-"+i;link.setAttribute("role","option");link.setAttribute("aria-selected","false");link.tabIndex=-1;
          const info=el("span","people-suggestion-info");
          info.append(el("strong","",entry.display_name),el("small","","@"+entry.username));
          link.append(avatarPicture(entry),info);list.append(link);items.push(link);
        }
        all.hidden=rows.length<=6;
      }catch(error){if(id===serial){status.hidden=false;status.textContent=userMessage(error);all.hidden=true;}}
    },180);
    status.hidden=false;
  }
  input.addEventListener("input",update);
  input.addEventListener("focus",update);
  input.addEventListener("keydown",event=>{
    if(event.isComposing)return;
    if(event.key==="Escape"&&!box.hidden){event.preventDefault();hide();}
    else if(event.key==="ArrowDown"&&items.length){event.preventDefault();select((selected+1)%items.length);}
    else if(event.key==="ArrowUp"&&items.length){event.preventDefault();select(selected<=0?items.length-1:selected-1);}
    else if(event.key==="Enter"&&!box.hidden&&selected>=0&&items[selected]){event.preventDefault();location.href=items[selected].href;}
  });
  formNode.addEventListener("focusout",event=>{if(!formNode.contains(event.relatedTarget))hide();});
  document.addEventListener("pointerdown",event=>{if(!formNode.contains(event.target))hide();});
  // Не теряем фокус поля до клика по ссылке подсказки.
  list.addEventListener("pointerdown",event=>{if(event.target.closest("a"))event.preventDefault();});
  formNode.addEventListener("submit",event=>{
    event.preventDefault();hide();
    if(ensureActivePage())userSearchPanel(input.value);
  });
}
function syncAccountProfile(){
  const control=$("account-name");control.hidden=!user;
  control.replaceChildren();
  control.title=user?"@"+user.username:"";
  if(user)control.append(avatarPicture(user),el("span","","@"+user.username));
}
function syncTheme(){
  const dark=document.documentElement.dataset.theme==="dark";
  const toggle=$("theme-toggle");
  // Старый HTML, открытый по закладке, тоже получает стабильную разметку.
  if(!toggle.querySelector(".theme-icon")||!toggle.querySelector(".theme-label .theme-destination-light")){
    const icon=el("span","theme-icon");icon.setAttribute("aria-hidden","true");
    const label=el("span","theme-label");label.setAttribute("aria-hidden","true");
    label.append(el("span","theme-destination-dark","Тёмная тема"),el("span","theme-destination-light","Светлая тема"));
    toggle.replaceChildren(icon,label);
  }
  toggle.querySelector(".theme-icon").textContent=dark?"☀︎":"☾";
  $("theme-toggle").setAttribute("aria-label",dark?"Светлая тема":"Тёмная тема");
  $("theme-toggle").title=dark?"Светлая тема":"Тёмная тема";
  $("theme-toggle").setAttribute("aria-pressed",String(dark));
}
syncTheme();
let themeTransition=null,themeTimer=null,themeTarget=document.documentElement.dataset.theme;
$("theme-toggle").addEventListener("click",()=>{
  const html=document.documentElement;
  themeTarget=themeTarget==="dark"?"light":"dark";
  const update=()=>{
    const theme=themeTarget;
    html.dataset.theme=theme;
    try{localStorage.setItem("wishtrack-theme",theme);}catch(e){}
    syncTheme();
    for(const canvas of document.querySelectorAll(".history-chart"))drawHistoryChart(canvas,chartData.get(canvas));
  };
  if(matchMedia("(prefers-reduced-motion: reduce)").matches){update();return;}
  if(typeof document.startViewTransition==="function"){
    // В современных браузерах плавно меняем кадр целиком, без изменения размеров.
    themeTransition?.skipTransition();
    const transition=document.startViewTransition(update);
    themeTransition=transition;
    transition.ready.catch(()=>{}); // Повторный клик может отменить ещё не начавшуюся анимацию.
    transition.finished.catch(()=>{}).finally(()=>{if(themeTransition===transition)themeTransition=null;});
    return;
  }
  clearTimeout(themeTimer);
  html.classList.add("theme-switching");
  // Обновляем вычисленные стили до смены цвета, чтобы запустить CSS-переход.
  void document.body.offsetWidth;
  update();
  themeTimer=setTimeout(()=>html.classList.remove("theme-switching"),540);
});
function wireAccount(){
  $("account-nav").hidden=false;
  $("login-btn").hidden=!!user;$("register-btn").hidden=!!user||setupRequired;
  // На стартовой странице Telegram уже есть в основном блоке.
  // На чужом вишлисте или отдельном желании оставляем вход в шапке.
  $("tg-nav").hidden=!!user||!telegramEnabled||setupRequired||(!detailId&&!profileUsername);
  $("tg-welcome").hidden=!!user||!telegramEnabled||setupRequired;
  if(telegramEnabled&&!setupRequired)$("welcome-login").className="button nav-button";
  for(const id of ["tg-nav","tg-welcome"])$(id).addEventListener("click",()=>startTelegram("login"));
  $("logout-btn").hidden=!user;$("my-list-link").hidden=!user;$("reservations-btn").hidden=!user;$("subscriptions-btn").hidden=!user;
  $("subscriptions-btn").addEventListener("click",async()=>{try{await subscriptionsPanel();}catch(error){showPanel("Сохранённые вишлисты",[el("p","form-error",userMessage(error))]);}});
  for(const id of ["subscribe-list","subscribe-detail"])$(id).addEventListener("click",toggleSubscription);
  $("reservations-btn").addEventListener("click",async()=>{try{await reservationsPanel();}catch(error){notify(userMessage(error));}});
  syncAccountProfile();
  $("account-name").addEventListener("click",profileForm);
  wirePeopleSuggestions();
  for(const id of ["login-btn","welcome-login"])$(id).addEventListener("click",()=>authForm(false));
  for(const id of ["register-btn","welcome-register"])$(id).addEventListener("click",()=>authForm(true));
  $("logout-btn").addEventListener("click",async()=>{try{await api("/auth/logout","POST");location.href="/";}catch(error){notify(userMessage(error));}});
  for(const [id,handler] of [["settings-btn",settingsForm],["stats-btn",statsPanel],["backup-btn",backupPanel],["share-list",()=>openShare("/u/"+user.username,"Поделиться вишлистом","Ссылка на вишлист")]]) {
    $(id).addEventListener("click",async()=>{try{await handler();}catch(error){notify(userMessage(error));}});
  }
}
function applyAccountInfo(me){
  user=me.user;setupRequired=me.setup_required;telegramEnabled=me.telegram_enabled;
  telegramLinked=me.telegram_linked;hasPassword=me.has_password;
}
function openDialog(){
  return dialog.open||confirmDialog.open||shareDialog.open||panelDialog.open;
}
function reloadCurrentPage(){
  if(navigatingAway)return;
  invalidatePage();
  document.body.style.visibility="hidden";
  location.reload();
}
async function recheckSession({refreshList=true}={}){
  if(!initialized||checkingSession||!ensureActivePage()||document.visibilityState==="hidden")return;
  checkingSession=true;
  const previous=user?.username??null;
  try{
    const me=await api("/auth/me");
    if(!ensureActivePage())return;
    if((me.user?.username??null)!==previous||me.setup_required!==setupRequired||
       me.telegram_enabled!==telegramEnabled){
      reloadCurrentPage();return;
    }
    // Не перерисовываем открытую форму, если личность не изменилась.
    if(openDialog())return;
    applyAccountInfo(me);
    syncAccountProfile();
    if(ownsList&&!detailId){profile=user;privacyUi();renderProfile();}
    if(refreshList)await load();
  }catch(error){if(!navigatingAway)notify(userMessage(error));}
  finally{checkingSession=false;}
}
async function initialize(){
  try{
    const me=await api("/auth/me");applyAccountInfo(me);
    document.body.classList.toggle("auth-screen",!detailId&&!profileUsername&&!user);
    document.body.classList.toggle("signed-in",!!user);
    wireAccount();
    if(!detailId&&!profileUsername&&!user){
      $("welcome").hidden=false;$("setup-message").hidden=!setupRequired;$("welcome-register").hidden=setupRequired;initialized=true;return;
    }
    $("workspace").hidden=false;
    if(!detailId){
      profile=profileUsername?await api("/profile/"+encodeURIComponent(profileUsername)):user;
      ownsList=!!user && user.username===profile.username;
      activeSort="manual";
      $("sort").value=activeSort;
      if(ownsList){
        $("sort").disabled=true;
        try{await api("/products/order/freeze","POST",{sort:"price_asc",only_if_unordered:true});}
        finally{$("sort").disabled=false;}
      }
      privacyUi();syncSubscriptionButtons();renderProfile();
      $("list-title").textContent=ownsList?"Мой вишлист":"Вишлист";
      if(!ownsList)$("list-title").setAttribute("aria-label","Вишлист: "+profile.display_name);
      $("add-product").hidden=!ownsList;$("archive-tab").hidden=!ownsList;$("deferred-tab").hidden=!ownsList;$("owner-tools").hidden=!ownsList;
      document.title=ownsList?"WishTrack — мой вишлист":"WishTrack — "+profile.display_name;
    }
    ready=true;await load();initialized=true;
  }catch(error){
    if(!ensureActivePage())return;
    $("workspace").hidden=false;$("hero").hidden=true;$("list-controls").hidden=true;$("owner-tools").hidden=true;
    notify(userMessage(error));
  }
}
// BFCache может вернуть DOM и JavaScript без повторной инициализации.
// Скрываем устаревший экран перед восстановлением и заново проверяем сессию.
window.addEventListener("pagehide",event=>{
  invalidatePage();
  if(event.persisted)document.body.style.visibility="hidden";
});
window.addEventListener("pageshow",event=>{
  if(event.persisted){
    navigatingAway=false;
    reloadCurrentPage();
  }
});
window.addEventListener("focus",()=>{void recheckSession();});
document.addEventListener("visibilitychange",()=>{
  if(document.visibilityState==="visible")void recheckSession();
});
initialize();
})();
