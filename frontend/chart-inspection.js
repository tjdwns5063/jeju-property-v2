function attachChartInspection(plot, scale, describeMarker) {
  plot.append(document.getElementById('chart-inspection').content.cloneNode(true));
  const svg = plot.querySelector('svg');
  const guide = plot.querySelector('.price-guide');
  const label = guide.firstElementChild;
  const tooltip = plot.querySelector('.marker-tooltip');
  const markerSelector = '.day-point, .transaction-point';
  const {left, right, top, bottom, low, high} = scale;
  const {width, height} = svg.viewBox.baseVal;
  const formatAmount = new Intl.NumberFormat('ko-KR');
  let activeMarker = null;

  function priceLabel(amount) {
    const rounded = Math.round(amount / 10000);
    const eok = Math.floor(Math.abs(rounded) / 10000);
    const man = Math.abs(rounded) % 10000;
    const parts = [eok && `${formatAmount.format(eok)}억`, man && `${formatAmount.format(man)}만`];
    const units = parts.filter(Boolean).join(' ');
    return units ? `약 ${rounded < 0 ? '-' : ''}${units} 원` : '약 0원';
  }

  guide.style.left = `${100 * left / width}%`;
  guide.style.right = `${100 * (1 - right / width)}%`;

  function setMarker(marker) {
    if (marker === activeMarker) return;
    activeMarker?.removeAttribute('aria-describedby');
    activeMarker = marker;
    tooltip.hidden = !marker;
    if (!marker) return;

    const {kind, price, detail} = describeMarker(marker);
    tooltip.querySelector('.marker-kind').textContent = kind;
    tooltip.querySelector('.marker-price').textContent = price;
    tooltip.querySelector('.marker-detail').textContent = detail;
    tooltip.classList.toggle('is-trade', marker.classList.contains('transaction-point'));
    marker.setAttribute('aria-describedby', tooltip.id);

    const box = plot.getBoundingClientRect();
    const point = marker.getBoundingClientRect();
    const x = point.left + point.width / 2 - box.left;
    const y = point.top + point.height / 2 - box.top;
    const gap = 12;
    const cardX = x + gap + tooltip.offsetWidth <= box.width ? x + gap : x - gap - tooltip.offsetWidth;
    const cardY = y >= tooltip.offsetHeight + gap ? y - gap - tooltip.offsetHeight : y + gap;
    tooltip.style.left = `${Math.max(0, cardX)}px`;
    tooltip.style.top = `${Math.min(cardY, box.height - tooltip.offsetHeight)}px`;
  }

  function hide() {
    guide.hidden = true;
    setMarker(null);
  }

  function inspect(x, y, marker) {
    if (!marker && (x < left || x > right || y < top || y > bottom)) {
      hide();
      return;
    }
    const guideY = Math.max(top, Math.min(bottom, y));
    const amount = low + (bottom - guideY) / (bottom - top) * (high - low);
    guide.hidden = false;
    guide.style.top = `${100 * guideY / height}%`;
    guide.classList.toggle('label-right', x < (left + right) / 2);
    label.textContent = priceLabel(amount);
    setMarker(marker);
  }

  svg.addEventListener('pointermove', event => {
    // preserveAspectRatio="none"이므로 화면의 가로·세로 배율을 각각 적용한다.
    const box = svg.getBoundingClientRect();
    inspect((event.clientX - box.left) * width / box.width,
      (event.clientY - box.top) * height / box.height, event.target.closest(markerSelector));
  });
  svg.addEventListener('focusin', event => {
    const marker = event.target.closest(markerSelector);
    if (!marker) return;
    const box = marker.getBBox();
    inspect(box.x + box.width / 2, box.y + box.height / 2, marker);
  });
  svg.addEventListener('pointerleave', hide);
  svg.addEventListener('pointercancel', hide);
  svg.addEventListener('focusout', hide);
  svg.addEventListener('keydown', event => {
    if (event.key === 'Escape') hide();
  });
}
