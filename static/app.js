"use strict";

const $ = id => document.getElementById(id);
const number = new Intl.NumberFormat("ru-RU");
const money = value => value == null ? "—" : number.format(value) + " ₽";
const date = value => value ? value.split("-").reverse().join(".") : "—";
const colors = ["#176457", "#a04623", "#31599f", "#6e4494", "#82671b"];
function node(tag, value) {
  const element = document.createElement(tag);
  if (value != null) element.textContent = value;
  return element;
}

function options(id, entries, selected) {
  const select = $(id);
  select.replaceChildren(...entries.map(([value, name]) => new Option(name, value)));
  if (entries.some(([value]) => value === selected)) select.value = selected;
}

function table(id, headers, rows, empty) {
  const target = $(id);
  if (!rows.length) {
    target.replaceChildren(node("p", empty));
    return;
  }
  const wrap = node("div");
  wrap.className = "table-wrap";
  const grid = node("table");
  const heading = grid.createTHead().insertRow();
  heading.append(...headers.map(label => node("th", label)));
  const body = grid.createTBody();
  for (const cells of rows) {
    const row = body.insertRow();
    for (const value of cells) {
      const cell = row.insertCell();
      if (value instanceof HTMLElement) cell.append(value);
      else cell.textContent = value;
    }
  }
  wrap.append(grid);
  target.replaceChildren(wrap);
}

async function json(path, params = {}) {
  const response = await fetch(path + "?" + new URLSearchParams(params));
  if (!response.ok) throw new Error("Сервер вернул код " + response.status);
  return response.json();
}

function draw(visible, canvasId = "chart", panel = "forecast") {
  const canvas = $(canvasId);
  if (!visible.length || $(panel).hidden || canvas.closest("[hidden], details:not([open])")) return;
  const width = canvas.clientWidth;
  const height = canvas.clientHeight;
  const scale = window.devicePixelRatio || 1;
  canvas.width = width * scale;
  canvas.height = height * scale;
  const ctx = canvas.getContext("2d");
  ctx.scale(scale, scale);
  ctx.font = "12px system-ui";
  const points = visible.flatMap(([, values]) => values);
  const days = points.map(([day]) => Date.parse(day));
  const amounts = points.map(([, price]) => price);
  const minDay = Math.min(...days);
  const maxDay = Math.max(...days);
  const minPrice = Math.min(...amounts);
  const maxPrice = Math.max(...amounts);
  const low = minPrice === maxPrice ? Math.max(0, minPrice - 1) : minPrice;
  const high = maxPrice === low ? low + 1 : maxPrice;
  const left = 78;
  const right = width - 18;
  const top = 14;
  const bottom = height - 108;
  const x = day => minDay === maxDay ? (left + right) / 2 :
    left + (Date.parse(day) - minDay) / (maxDay - minDay) * (right - left);
  const y = price => bottom - (price - low) / (high - low) * (bottom - top);
  ctx.textAlign = "right";
  for (let tick = 0; tick <= 4; tick++) {
    const value = low + (high - low) * tick / 4;
    ctx.strokeStyle = "#dce8e1";
    ctx.beginPath();
    ctx.moveTo(left, y(value));
    ctx.lineTo(right, y(value));
    ctx.stroke();
    ctx.fillStyle = "#34534d";
    ctx.fillText(money(Math.round(value)), left - 6, y(value) + 4);
  }
  ctx.textAlign = "left";
  ctx.fillText(date(new Date(minDay).toISOString().slice(0, 10)), left, bottom + 19);
  if (maxDay !== minDay) {
    ctx.textAlign = "right";
    ctx.fillText(date(new Date(maxDay).toISOString().slice(0, 10)), right, bottom + 19);
  }
  ctx.textAlign = "left";
  visible.forEach(([name, values], index) => {
    ctx.fillStyle = colors[index];
    values.forEach(([day, price]) => {
      ctx.beginPath();
      ctx.arc(x(day), y(price), 3.5, 0, Math.PI * 2);
      ctx.fill();
    });
    ctx.fillText(name, 10, bottom + 35 + 15 * index, width - 20);
  });
}

const value = id => $(id).value;
const distinct = values => [...new Set(values.filter(Boolean))].sort((a,b) => a.localeCompare(b, "ru"));
let offers = [], variants = [], graph = [], forecastVersion = 0, historyVersion = 0;

function link(label, url) {
  const anchor = node("a", label);
  anchor.href = url;
  return anchor;
}

function hideHistory() {
  historyVersion++;
  $("productHistory").hidden = true;
}

function showPrices(id, predictions) {
  const points = predictions.filter(p => p.point);
  if (!points.length) {
    $(id).replaceChildren(node("p", "Недостаточно истории для прогноза цены."));
    return;
  }
  const cards = node("div");
  cards.className = "price-cards";
  for (const {horizon,point} of points) {
    const card = node("div");
    card.className = "card price-estimate";
    card.append(node("span", "Через " + horizon + " дней"), node("strong", money(point.price)),
      node("small", "На " + date(point.target)));
    cards.append(card);
  }
  $(id).replaceChildren(cards);
}

async function minima(product) {
  const version = ++historyVersion;
  const params = product.product_id ? {product:product.product_id, day:product.day} :
    product.kind === "market_reference" ? {listing:product.listing_id} : null;
  const {history: rows, predictions} = params
    ? await json("/api/product", params)
    : {history: [], predictions: []};
  if (version !== historyVersion) return;
  $("productTitle").textContent = product.title;
  const matched = offers.filter(r => r.kind !== "market_reference" && offerKey(r) === offerKey(product))
    .sort((a,b) => a.price-b.price);
  const observed = matched[0]?.price ?? product.price;
  const reference = product.kind === "market_reference";
  $("observedPrice").textContent = observed == null ? "Цена пока не опубликована." :
    (reference ? "Рыночная цена" : "Минимальная цена предложения") +
    " на " + date(product.day) + " — " + money(observed);
  $("estimateTitle").textContent = "Прогноз минимальной цены";
  let estimates = predictions;
  let note = predictions.length ? "Расчёт от " + date(predictions[0].point.asof) +
    " по истории дневных минимумов." : "";
  if (!predictions.length && observed > 0) {
    $("estimateTitle").textContent = "Базовый прогноз по последней цене";
    estimates = [14, 28].map(horizon => {
      const target = new Date(product.day + "T00:00:00Z");
      target.setUTCDate(target.getUTCDate() + horizon);
      return {horizon, point:{price:observed, target:target.toISOString().slice(0,10)}};
    });
    note = "Истории для регрессии пока мало. Базовый прогноз предполагает, что последняя наблюдаемая цена сохранится.";
  }
  showPrices("retailPrediction", estimates);
  $("retailNote").textContent = note;
  table("matched", ["Дата","Продавец","Цена"], matched
    .map(r => [date(r.day), r.seller || r.platform, link(money(r.price), r.url)]), "Нет предложений за эту дату.");
  table("minima", ["Дата", "Продавец", "Минимум"], rows.sort((a,b) => b.day.localeCompare(a.day))
    .map(r => [date(r.day), r.seller, money(r.price)]), "Архивных цен пока нет.");
  $("productHistory").hidden = false;
  $("productHistory").scrollIntoView({block:"start"});
}

function populateSellers() {
  const available = offers.filter(r => !value("channel") || r.channel === value("channel"));
  options("seller", [["","Все продавцы"], ...distinct(available.map(r => r.seller)).map(s => [s,s])], value("seller"));
}

function offerKey(row) {
  return JSON.stringify([row.channel, row.product_id || row.listing_id, row.day]);
}

function renderOffers() {
  hideHistory();
  const search = value("search").trim().toLowerCase();
  const invalid = !$("filters").checkValidity() ||
    (value("lower") && value("upper") && +value("lower") > +value("upper"));
  const groups = new Map();
  for (const offer of offers) {
    if ((value("channel") && offer.channel !== value("channel")) ||
        (value("day") && offer.day !== value("day")) ||
        !offer.title.toLowerCase().includes(search)) continue;
    const key = offerKey(offer);
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(offer);
  }

  const products = [];
  for (const all of groups.values()) {
    const sellers = distinct(all.map(row => row.seller));
    if ($("multi").checked && sellers.length < 2) continue;
    const visible = all.filter(row =>
      (!value("seller") || row.seller === value("seller")) &&
      (!value("lower") || row.price >= +value("lower")) &&
      (!value("upper") || (row.price != null && row.price <= +value("upper"))));
    if (invalid || !visible.length) continue;
    visible.sort((a,b) => a.price - b.price);
    products.push({first: visible[0], last: visible[visible.length-1], sellers});
  }
  products.sort((a,b) => b.first.day.localeCompare(a.first.day) ||
    b.sellers.length - a.sellers.length || a.first.price - b.first.price);
  const fragment = document.createDocumentFragment();
  for (const {first, last, sellers} of products) {
    const row = node("tr");
    const button = node("button", first.title);
    button.type = "button";
    button.className = "product-link";
    button.onclick = () => run(() => minima(first));
    row.insertCell().append(button);
    row.insertCell().textContent = first.price === last.price ? money(first.price) :
      number.format(first.price) + " – " + money(last.price);
    const sellerCell = row.insertCell();
    sellerCell.textContent = sellers.length > 1 ? "Продавцов: " + sellers.length :
      sellers[0] || (first.kind === "market_reference" ? "Рыночная цена" : "Продавец не указан");
    if (sellers.length > 1) sellerCell.append(node("small", sellers.join(", ")));
    else if (first.platform && first.platform !== sellers[0]) sellerCell.append(node("small", first.platform));
    row.insertCell().textContent = date(first.day);
    fragment.append(row);
  }
  $("catalogRows").replaceChildren(fragment);
  $("count").textContent = invalid ? "Проверьте границы цены." : "Карточек по выбранным условиям: " + products.length;
  $("empty").hidden = products.length > 0;
}

async function renderForecast(variant) {
  const version = ++forecastVersion;
  $("asof").textContent = "Расчёт прогноза…";
  for (const id of ["predictions","history"]) $(id).replaceChildren();
  graph = [];
  $("chart").hidden = true;
  const {history, predictions} = await json("/api/forecast", {variant});
  if (version !== forecastVersion) return;
  const points = predictions.filter(p => p.point);
  const latest = history[history.length-1];
  $("asof").textContent = "Новые устройства · Россия · последнее наблюдение " + date(latest.day);
  showPrices("predictions", predictions);
  if (points.length) $("asof").textContent += " · расчёт от " + date(points[0].point.asof);
  table("history", ["Дата","Медиана","Минимум","Цен"], [...history].reverse().map(r =>
    [date(r.day),money(r.median_rub),money(r.minimum_rub),r.sample_count]), "Нет наблюдений.");
  graph = [["Наблюдаемая медиана",history.map(r => [r.day,r.median_rub])]];
  if (points.length) graph.push(["Прогноз цены", points.map(p => [p.point.target,p.point.price])]);
  $("chart").hidden = false;
  draw(graph);
}

function run(task) {
  $("status").textContent = "";
  return task().catch(error => { $("status").textContent = error.message; });
}

document.querySelectorAll("[data-panel]").forEach(button => button.onclick = () => {
  const panel = button.dataset.panel;
  document.querySelectorAll(".panel").forEach(s => { s.hidden = s.id !== panel; });
  document.querySelectorAll("[data-panel]").forEach(b => b.setAttribute("aria-pressed", String(b === button)));
  if (panel === "forecast") draw(graph);
});
function closeForecast() {
  forecastVersion++;
  graph = [];
  $("forecastDetail").hidden = true;
}
function listForecasts() {
  closeForecast();
  const term = value("forecastSearch").trim().toLowerCase();
  const rows = variants.filter(v => (!value("group") || v.group === value("group")) &&
    (v.model + " " + v.storage).toLowerCase().includes(term));
  table("forecastList", ["Товар", "Накопитель"], rows.map(v => {
    const button = node("button", v.model);
    button.className = "product-link";
    button.onclick = () => {
      $("forecastTitle").textContent = v.model + " · " + v.storage;
      $("forecastDetail").hidden = false;
      $("forecastDetail").scrollIntoView({block:"start"});
      run(() => renderForecast(v.id));
    };
    return [button, v.storage];
  }), "Подходящих товаров нет. Измените фильтры.");
}
$("forecastSearch").oninput = $("group").onchange = listForecasts;
$("closeForecast").onclick = closeForecast;
$("filters").onsubmit = event => event.preventDefault();
$("filters").oninput = event => { if (event.target.id === "channel") populateSellers(); renderOffers(); };
$("filters").onreset = () => setTimeout(() => { populateSellers(); renderOffers(); }, 0);
$("closeHistory").onclick = hideHistory;
window.addEventListener("resize", () => draw(graph));
run(async () => {
  const [rows, models] = await Promise.all([json("/api/offers"),json("/api/variants")]);
  offers = rows.map(r => ({...r, channel:r.kind === "market_reference" ? "Рыночные цены" : r.platform || "Розничные магазины"}));
  options("channel", [["","Все"], ...distinct(offers.map(r => r.channel)).map(s => [s,s])]);
  options("day", [["","Все даты"], ...distinct(offers.map(r => r.day)).reverse().map(d => [d,date(d)])]);
  populateSellers();
  renderOffers();
  variants = models;
  options("group", [["","Все категории"], ...distinct(variants.map(v => v.group)).map(s => [s,s])]);
  listForecasts();
});
