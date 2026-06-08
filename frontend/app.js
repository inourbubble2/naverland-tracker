const state = {
  properties: [],
  filtered: [],
  trade: "all",
  query: "",
  sort: "newest",
  selected: null,
  favoriteOnly: false,
  commuteConfigured: false,
  commuteMaxMinutes: 30,
};

const els = {
  list: document.querySelector("#property-list"),
  loading: document.querySelector("#loading-state"),
  empty: document.querySelector("#empty-state"),
  error: document.querySelector("#error-state"),
  errorMessage: document.querySelector("#error-message"),
  refresh: document.querySelector("#refresh-button"),
  retry: document.querySelector("#retry-button"),
  search: document.querySelector("#search-input"),
  sort: document.querySelector("#sort-select"),
  resultCount: document.querySelector("#result-count"),
  activeSummary: document.querySelector("#active-summary"),
  syncStatus: document.querySelector("#sync-status"),
  drawer: document.querySelector("#detail-drawer"),
  drawerContent: document.querySelector("#drawer-content"),
  drawerBackdrop: document.querySelector("#drawer-backdrop"),
  closeDrawer: document.querySelector("#close-drawer"),
  summaryTotal: document.querySelector("#summary-total"),
  summaryMonthly: document.querySelector("#summary-monthly"),
  summaryJeonse: document.querySelector("#summary-jeonse"),
  summaryPhotos: document.querySelector("#summary-photos"),
  configNotice: document.querySelector("#config-notice"),
  configNoticeMessage: document.querySelector("#config-notice-message"),
  favoriteFilter: document.querySelector("#favorite-filter"),
};

function escapeHtml(value) {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#039;");
}

function parseKoreanPrice(value) {
  const normalized = String(value || "").replaceAll(",", "").replaceAll(" ", "");
  const match = normalized.match(/^(?:(\d+)억)?(\d+)?$/);
  if (!match || (!match[1] && !match[2])) return Number.POSITIVE_INFINITY;
  return Number(match[1] || 0) * 10000 + Number(match[2] || 0);
}

function priceParts(property) {
  if (property.trade_type_code === "B2") {
    const [deposit = "", rent = ""] = String(property.price).split("/");
    return {
      deposit: parseKoreanPrice(deposit),
      rent: parseKoreanPrice(rent),
    };
  }
  return {
    deposit: parseKoreanPrice(property.price),
    rent: 0,
  };
}

function mediaUrl(url) {
  return `/media?url=${encodeURIComponent(url)}`;
}

function formattedDate(value, includeTime = false) {
  if (!value) return "-";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) {
    if (/^\d{8}$/.test(value)) {
      return `${value.slice(0, 4)}.${value.slice(4, 6)}.${value.slice(6, 8)}`;
    }
    return value;
  }
  return new Intl.DateTimeFormat("ko-KR", {
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    ...(includeTime ? { hour: "2-digit", minute: "2-digit" } : {}),
  }).format(date);
}

function propertyType(property) {
  return (
    property.raw?.realEstateTypeName ||
    property.raw?.articleRealEstateTypeName ||
    property.raw?.realestateTypeName ||
    "주거 매물"
  );
}

function summaryText() {
  const parts = [];
  if (state.trade !== "all") parts.push(state.trade === "B2" ? "월세" : "전세");
  if (state.favoriteOnly) parts.push("찜한 매물");
  if (state.query) parts.push(`"${state.query}" 검색`);
  return parts.length ? `${parts.join(" · ")} 조건 적용 중` : "전체 저장 매물을 표시합니다.";
}

function applyFilters() {
  const query = state.query.trim().toLocaleLowerCase("ko");
  state.filtered = state.properties.filter((property) => {
    if (
      state.commuteConfigured &&
      (
        property.commute_checked_at == null ||
        property.commute_minutes == null ||
        property.commute_minutes > state.commuteMaxMinutes
      )
    ) {
      return false;
    }
    if (state.trade !== "all" && property.trade_type_code !== state.trade) {
      return false;
    }
    if (state.favoriteOnly && !property.is_favorite) return false;
    if (!query) return true;
    const haystack = [
      property.article_id,
      property.complex_name,
      property.building_name,
      property.trade_type_name,
      property.price,
      property.description,
      property.realtor_name,
      property.realtor_phone,
      property.floor,
      property.direction,
      propertyType(property),
    ]
      .join(" ")
      .toLocaleLowerCase("ko");
    return haystack.includes(query);
  });

  state.filtered.sort((a, b) => {
    if (state.sort === "confirmed") {
      return String(b.confirmed_date).localeCompare(String(a.confirmed_date));
    }
    if (state.sort === "deposit-low") {
      return priceParts(a).deposit - priceParts(b).deposit;
    }
    if (state.sort === "rent-low") {
      return priceParts(a).rent - priceParts(b).rent;
    }
    if (state.sort === "photos-high") {
      return b.image_urls.length - a.image_urls.length;
    }
    if (state.sort === "commute-low") {
      return (a.commute_minutes ?? Infinity) - (b.commute_minutes ?? Infinity);
    }
    return String(b.first_seen_at).localeCompare(String(a.first_seen_at));
  });

  renderList();
}

function renderSummary() {
  const scoped = state.properties.filter(
    (item) =>
      !state.commuteConfigured ||
      (
        item.commute_checked_at != null &&
        item.commute_minutes != null &&
        item.commute_minutes <= state.commuteMaxMinutes
      ),
  );
  const monthly = scoped.filter((item) => item.trade_type_code === "B2").length;
  const jeonse = scoped.filter((item) => item.trade_type_code === "B1").length;
  const withPhotos = scoped.filter((item) => item.image_urls.length > 0).length;
  els.summaryTotal.textContent = scoped.length.toLocaleString("ko-KR");
  els.summaryMonthly.textContent = monthly.toLocaleString("ko-KR");
  els.summaryJeonse.textContent = jeonse.toLocaleString("ko-KR");
  els.summaryPhotos.textContent = withPhotos.toLocaleString("ko-KR");
}

function renderList() {
  els.loading.classList.add("is-hidden");
  els.error.classList.add("is-hidden");
  els.resultCount.textContent = `${state.filtered.length.toLocaleString("ko-KR")}건 표시 중`;
  els.activeSummary.textContent = summaryText();

  if (!state.filtered.length) {
    els.list.innerHTML = "";
    els.empty.classList.remove("is-hidden");
    return;
  }

  els.empty.classList.add("is-hidden");
  els.list.innerHTML = state.filtered.map(cardTemplate).join("");
  els.list.querySelectorAll(".favorite-button").forEach((button) => {
    button.addEventListener("click", async (event) => {
      event.stopPropagation();
      await toggleFavorite(button.dataset.id);
    });
    button.addEventListener("keydown", (event) => event.stopPropagation());
  });
  els.list.querySelectorAll(".property-card").forEach((card) => {
    card.addEventListener("click", () => openDrawer(card.dataset.id));
    card.addEventListener("keydown", (event) => {
      if (event.key === "Enter" || event.key === " ") {
        event.preventDefault();
        openDrawer(card.dataset.id);
      }
    });
  });
}

function cardTemplate(property) {
  const photo = property.image_urls[0];
  const areas = [
    property.exclusive_area_m2 ? `전용 ${property.exclusive_area_m2}㎡` : "",
    property.floor ? `${property.floor}층` : "",
    property.direction,
  ].filter(Boolean);
  const media = photo
    ? `<img src="${mediaUrl(photo)}" alt="${escapeHtml(property.complex_name)} 매물 사진" loading="lazy">`
    : `<div class="no-photo">등록된 사진 없음</div>`;

  return `
    <article
      class="property-card"
      data-id="${escapeHtml(property.article_id)}"
      tabindex="0"
      role="button"
      aria-label="${escapeHtml(property.complex_name)} 상세 보기"
    >
      <div class="card-media">
        ${media}
        <span class="trade-badge">${escapeHtml(property.trade_type_name)}</span>
        <span class="media-count">사진 ${property.image_urls.length}</span>
        <button
          class="favorite-button ${property.is_favorite ? "is-favorite" : ""}"
          type="button"
          data-id="${escapeHtml(property.article_id)}"
          aria-label="${property.is_favorite ? "찜 해제" : "찜하기"}"
          aria-pressed="${property.is_favorite ? "true" : "false"}"
        >
          ${property.is_favorite ? "찜됨" : "찜"}
        </button>
      </div>
      <div class="card-body">
        <div class="price-row">
          <strong class="price">${escapeHtml(property.price)}</strong>
          <span class="property-type">${escapeHtml(propertyType(property))}</span>
        </div>
        <h3 class="card-title">${escapeHtml(property.complex_name)} ${escapeHtml(property.building_name)}</h3>
        <p class="card-description">${escapeHtml(property.description || "등록된 매물 설명이 없습니다.")}</p>
        <div class="card-meta">
          ${
            property.commute_minutes != null
              ? `<span class="commute-time">회사 ${escapeHtml(property.commute_minutes)}분</span>`
              : ""
          }
          ${areas.map((value) => `<span>${escapeHtml(value)}</span>`).join("")}
        </div>
        <div class="card-footer">
          <span class="card-contact">
            <strong>${escapeHtml(property.realtor_name || "중개사 정보 없음")}</strong>
            ${property.realtor_phone ? `<span>${escapeHtml(property.realtor_phone)}</span>` : ""}
          </span>
          <span>확인 ${formattedDate(property.confirmed_date)}</span>
        </div>
      </div>
    </article>
  `;
}

function detailPair(label, value) {
  return `
    <div class="detail-pair">
      <dt>${escapeHtml(label)}</dt>
      <dd>${escapeHtml(value || "-")}</dd>
    </div>
  `;
}

function openDrawer(articleId) {
  const property = state.properties.find((item) => item.article_id === articleId);
  if (!property) return;
  state.selected = property;

  const gallery = property.image_urls.length
    ? `
      <div class="gallery">
        ${property.image_urls
          .map(
            (url, index) => `
              <button class="gallery-button" type="button" data-image="${escapeHtml(url)}">
                <img
                  src="${mediaUrl(url)}"
                  alt="${escapeHtml(property.complex_name)} 사진 ${index + 1}"
                  loading="${index === 0 ? "eager" : "lazy"}"
                >
              </button>
            `,
          )
          .join("")}
      </div>
    `
    : `<div class="state-panel"><p>등록된 매물 사진이 없습니다.</p></div>`;

  const details = [
    ["매물 ID", property.article_id],
    ["거래 유형", property.trade_type_name],
    ["가격", property.price],
    ["매물 유형", propertyType(property)],
    ["공급 면적", property.supply_area_m2 ? `${property.supply_area_m2}㎡` : "-"],
    ["전용 면적", property.exclusive_area_m2 ? `${property.exclusive_area_m2}㎡` : "-"],
    ["층", property.floor],
    ["방향", property.direction],
    ["면적 타입", property.area_name],
    ["동", property.building_name],
    ["중개사", property.realtor_name],
    ["중개사 휴대전화", property.realtor_phone],
    [
      "회사까지 대중교통",
      property.commute_minutes != null ? `약 ${property.commute_minutes}분` : "-",
    ],
    [
      "통근 경로 거리",
      property.commute_distance_meters != null
        ? `${(property.commute_distance_meters / 1000).toFixed(1)}km`
        : "-",
    ],
    ["통근 시간 확인", formattedDate(property.commute_checked_at, true)],
    ["확인일", formattedDate(property.confirmed_date)],
    ["최초 저장", formattedDate(property.first_seen_at, true)],
    ["알림 발송", formattedDate(property.notified_at, true)],
    ["위도", property.latitude],
    ["경도", property.longitude],
    ["사진 수", `${property.image_urls.length}장`],
    ["검색 대상 ID", property.complex_id],
  ];

  els.drawerContent.innerHTML = `
    <section class="detail-hero">
      <div>
        <p class="section-label">${escapeHtml(property.trade_type_name)} · ${escapeHtml(propertyType(property))}</p>
        <h3>${escapeHtml(property.complex_name)} ${escapeHtml(property.building_name)}</h3>
        <p class="detail-price">${escapeHtml(property.price)}</p>
      </div>
      <div class="detail-actions">
        <button
          class="detail-favorite-button ${property.is_favorite ? "is-favorite" : ""}"
          id="detail-favorite-button"
          type="button"
          aria-pressed="${property.is_favorite ? "true" : "false"}"
        >
          ${property.is_favorite ? "찜 해제" : "찜하기"}
        </button>
        ${
          property.realtor_phone
            ? `<a class="call-link" href="tel:${escapeHtml(property.realtor_phone)}">중개사 전화하기</a>`
            : ""
        }
        <a class="external-link" href="${escapeHtml(property.source_url)}" target="_blank" rel="noopener noreferrer">
          네이버에서 보기
        </a>
        <button class="delete-property-button" id="delete-property-button" type="button">
          삭제
        </button>
      </div>
    </section>
    ${gallery}
    <section class="detail-section">
      <h4>매물 설명</h4>
      <p class="detail-description">${escapeHtml(property.description || "등록된 상세 설명이 없습니다.")}</p>
    </section>
    <section class="detail-section">
      <h4>저장 정보</h4>
      <dl class="detail-grid">${details.map(([label, value]) => detailPair(label, value)).join("")}</dl>
    </section>
    <section class="detail-section">
      <details class="raw-details">
        <summary>네이버 원본 데이터 보기</summary>
        <pre class="raw-json">${escapeHtml(JSON.stringify(property.raw, null, 2))}</pre>
      </details>
    </section>
  `;

  els.drawerContent.querySelectorAll(".gallery-button").forEach((button) => {
    button.addEventListener("click", () => openLightbox(button.dataset.image, property.complex_name));
  });
  els.drawerContent
    .querySelector("#detail-favorite-button")
    .addEventListener("click", () => toggleFavorite(property.article_id, true));
  els.drawerContent
    .querySelector("#delete-property-button")
    .addEventListener("click", () => deleteProperty(property.article_id));

  els.drawer.classList.add("is-open");
  els.drawer.setAttribute("aria-hidden", "false");
  els.drawerBackdrop.hidden = false;
  document.body.style.overflow = "hidden";
  els.closeDrawer.focus();
}

function closeDrawer() {
  els.drawer.classList.remove("is-open");
  els.drawer.setAttribute("aria-hidden", "true");
  els.drawerBackdrop.hidden = true;
  document.body.style.overflow = "";
  state.selected = null;
}

function openLightbox(url, name) {
  const button = document.createElement("button");
  button.className = "lightbox";
  button.type = "button";
  button.setAttribute("aria-label", "확대 사진 닫기");
  button.innerHTML = `<img src="${mediaUrl(url)}" alt="${escapeHtml(name)} 확대 사진">`;
  button.addEventListener("click", () => button.remove());
  document.body.append(button);
  button.focus();
}

async function toggleFavorite(articleId, reopenDrawer = false) {
  const property = state.properties.find((item) => item.article_id === articleId);
  if (!property) return;
  const nextValue = !property.is_favorite;
  try {
    const response = await fetch(
      `/properties/${encodeURIComponent(articleId)}/favorite?favorite=${nextValue}`,
      { method: "PUT", headers: { Accept: "application/json" } },
    );
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    property.is_favorite = nextValue;
    renderSummary();
    applyFilters();
    if (reopenDrawer || state.selected?.article_id === articleId) {
      openDrawer(articleId);
    }
  } catch (error) {
    window.alert(`찜 상태를 저장하지 못했습니다: ${error.message}`);
  }
}

async function deleteProperty(articleId) {
  const property = state.properties.find((item) => item.article_id === articleId);
  if (!property) return;
  const name = [property.complex_name, property.building_name].filter(Boolean).join(" ");
  if (!window.confirm(`${name} 매물을 삭제할까요?\n다음 크롤링에서도 다시 표시되지 않습니다.`)) {
    return;
  }

  try {
    const response = await fetch(`/properties/${encodeURIComponent(articleId)}`, {
      method: "DELETE",
      headers: { Accept: "application/json" },
    });
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    state.properties = state.properties.filter((item) => item.article_id !== articleId);
    closeDrawer();
    renderSummary();
    applyFilters();
  } catch (error) {
    window.alert(`매물을 삭제하지 못했습니다: ${error.message}`);
  }
}

async function loadProperties() {
  els.loading.classList.remove("is-hidden");
  els.list.innerHTML = "";
  els.empty.classList.add("is-hidden");
  els.error.classList.add("is-hidden");
  els.refresh.disabled = true;
  els.syncStatus.textContent = "데이터 불러오는 중";

  try {
    const [propertiesResponse, healthResponse] = await Promise.all([
      fetch("/properties?include_raw=true", {
        headers: { Accept: "application/json" },
      }),
      fetch("/health", { headers: { Accept: "application/json" } }),
    ]);
    if (!propertiesResponse.ok) throw new Error(`HTTP ${propertiesResponse.status}`);
    const payload = await propertiesResponse.json();
    const health = healthResponse.ok ? await healthResponse.json() : null;
    state.properties = payload.items || [];
    renderConfigNotice(health);
    renderSummary();
    applyFilters();
    els.syncStatus.textContent = `${formattedDate(new Date().toISOString(), true)} 갱신`;
  } catch (error) {
    els.loading.classList.add("is-hidden");
    els.error.classList.remove("is-hidden");
    els.errorMessage.textContent = `오류: ${error.message}`;
    els.syncStatus.textContent = "불러오기 실패";
  } finally {
    els.refresh.disabled = false;
  }
}

function renderConfigNotice(health) {
  const commute = health?.commute;
  state.commuteConfigured = Boolean(commute?.configured);
  state.commuteMaxMinutes = commute?.max_minutes ?? 30;
  if (!commute?.configured) {
    els.configNotice.classList.remove("is-hidden");
    els.configNoticeMessage.textContent =
      "GOOGLE_MAPS_API_KEY를 설정하면 갈월동·후암동 매물의 한강대로 372까지 30분 이내 통근 여부도 계산합니다.";
    return;
  }
  const unchecked = state.properties.filter(
    (item) => item.commute_checked_at == null,
  ).length;
  if (unchecked > 0) {
    els.configNotice.classList.remove("is-hidden");
    els.configNoticeMessage.textContent =
      `아직 통근 시간이 계산되지 않은 저장 매물이 ${unchecked}건 있습니다. 첫 스케줄 실행 후 갱신됩니다.`;
    return;
  }
  els.configNotice.classList.add("is-hidden");
}

document.querySelectorAll("[data-trade]").forEach((button) => {
  button.addEventListener("click", () => {
    document.querySelectorAll("[data-trade]").forEach((item) => item.classList.remove("is-active"));
    button.classList.add("is-active");
    state.trade = button.dataset.trade;
    applyFilters();
  });
});

els.search.addEventListener("input", () => {
  state.query = els.search.value;
  applyFilters();
});
els.sort.addEventListener("change", () => {
  state.sort = els.sort.value;
  applyFilters();
});
els.favoriteFilter.addEventListener("click", () => {
  state.favoriteOnly = !state.favoriteOnly;
  els.favoriteFilter.classList.toggle("is-active", state.favoriteOnly);
  els.favoriteFilter.setAttribute("aria-pressed", String(state.favoriteOnly));
  applyFilters();
});
els.refresh.addEventListener("click", loadProperties);
els.retry.addEventListener("click", loadProperties);
els.closeDrawer.addEventListener("click", closeDrawer);
els.drawerBackdrop.addEventListener("click", closeDrawer);
document.addEventListener("keydown", (event) => {
  if (event.key === "Escape" && state.selected) closeDrawer();
});

loadProperties();
