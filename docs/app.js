/* PROJECT DOUBLE - dashboard renderer.
   Reads snapshot.json (written by the Python engine) or, in the local
   version, the same JSON served by the local server. No third-party code. */
(function () {
  "use strict";
  var state = null;
  var controlAvailable = null; // null = unknown, false = static page

  function esc(v) {
    return String(v == null ? "" : v).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
    });
  }
  function money(v, digits) {
    var d = digits == null ? 2 : digits;
    var n = Number(v || 0);
    return (n < 0 ? "-" : "") + Math.abs(n).toLocaleString("en-US", {
      minimumFractionDigits: d, maximumFractionDigits: d });
  }
  function signed(v, digits) {
    var n = Number(v || 0);
    return (n > 0 ? "+" : "") + money(n, digits);
  }
  var SETUP_AR = { BREAKOUT: "اختراق", TREND_CHANGE: "تغيّر اتجاه", VOLUME_SPIKE: "حجم غير معتاد" };
  var EXIT_AR = { TARGET: "الهدف", STOP: "الوقف", TIME: "انتهاء المدة" };
  function setupAr(v) {
    if (!v) return "";
    if (SETUP_AR[v]) return SETUP_AR[v];
    if (String(v).indexOf("STOP") === 0) return "الوقف (شمعة لامست المستويين)";
    return String(v);
  }
  function cls(v) { return Number(v) > 0 ? "pos" : (Number(v) < 0 ? "neg" : "dim"); }
  function ago(ms) {
    var s = Math.max(0, Math.round((Date.now() - ms) / 1000));
    if (s < 90) return "قبل " + s + " ثانية";
    var m = Math.round(s / 60);
    if (m < 90) return "قبل " + m + " دقيقة";
    var h = Math.round(m / 60);
    if (h < 48) return "قبل " + h + " ساعة";
    return "قبل " + Math.round(h / 24) + " يوم";
  }

  function kpi(label, value, sub, klass) {
    return '<div class="card kpi"><div class="label">' + esc(label) + '</div>' +
      '<div class="value ' + (klass || "") + '">' + value + '</div>' +
      '<div class="sub">' + (sub || "") + '</div></div>';
  }

  function render(snap) {
    state = snap;
    var st = snap.stats || {};
    var meta = snap.meta || {};
    var run = snap.run || {};
    var genMs = meta.generated_at_epoch || (meta.generated_at ? Date.parse(meta.generated_at) : Date.now());
    var ageMin = (Date.now() - genMs) / 60000;

    document.getElementById("runState").textContent =
      run.finished ? "انتهت جلسة العرض" : (run.running ? "قيد التشغيل" : "متوقف مؤقتًا");
    document.getElementById("runState").className = "badge " + (run.running ? "live" : "stale");

    var ageEl = document.getElementById("snapAge");
    ageEl.textContent = "لقطة " + ago(genMs);
    ageEl.className = "badge " + (ageMin > 30 ? "stale" : "live");
    ageEl.title = "وقت اللقطة: " + (meta.generated_at || "");

    var kp = [];
    kp.push(kpi("الرصيد الافتراضي", money(st.equity) + " $", "البداية " + money(st.starting_cash, 0) + " $", ""));
    kp.push(kpi("صافي الربح/الخسارة بعد التكاليف", signed(st.net_pnl) + " $",
      signed(st.net_pnl_pct, 2) + "% من رأس المال", cls(st.net_pnl)));
    kp.push(kpi("أقصى تراجع", money(st.max_drawdown) + " $",
      money(st.max_drawdown_pct, 2) + "% من أعلى رصيد", st.max_drawdown_pct > 5 ? "amber" : ""));
    kp.push(kpi("عدد الصفقات", String(st.trades || 0),
      "رابحة " + (st.wins || 0) + " · خاسرة " + (st.losses || 0), ""));
    kp.push(kpi("نسبة الصفقات الرابحة", money(st.win_rate, 1) + "%",
      "معامل الربح: " + (st.profit_factor == null ? "غير محدد" : money(st.profit_factor, 2)), ""));
    kp.push(kpi("التكاليف المدفوعة", money(st.fees_paid) + " $",
      "عمولات + انزلاق محتسب", "dim"));
    kp.push(kpi("إعدادات مرفوضة", String(st.rejections || 0),
      "من إدارة المخاطر والتنفيذ", "dim"));
    var targetPct = Math.max(0, Math.min(100, ((st.equity || 0) / (st.target || 20000)) * 100));
    kp.push(kpi("الهدف التجريبي", money(st.target, 0) + " $",
      '<div class="bar" style="margin-top:6px"><i style="width:' + targetPct.toFixed(1) + '%"></i></div>' +
      '<span style="font-size:11px">' + targetPct.toFixed(1) + "% من الهدف — للعرض فقط</span>", "dim"));
    document.getElementById("kpis").innerHTML = kp.join("");

    renderChart(snap.equity_curve || [], st.starting_cash || 10000);

    var agents = (snap.agents || []).map(function (a) {
      var counters = Object.keys(a.counters || {}).map(function (k) {
        return k + ": " + a.counters[k];
      }).join(" · ");
      return '<div class="agent"><div class="name">' + esc(a.name_ar || a.name) + '</div>' +
        '<span class="st s-' + esc(a.state) + '">' + esc(a.state) + '</span>' +
        '<div class="msg">' + esc(a.message) + '</div>' +
        '<div class="cnt">' + esc(counters) + (a.last_run ? " · " + esc(a.last_run) : "") + '</div></div>';
    }).join("");
    document.getElementById("agents").innerHTML = agents || '<div class="empty">لا توجد حالة بعد.</div>';

    var pos = snap.positions || [];
    document.getElementById("positions").innerHTML = pos.length ? table(
      ["الرمز", "الكمية", "سعر الدخول", "الوقف", "الهدف", "السعر الحالي", "ربح/خسارة غير محقق", "الشماع"],
      pos.map(function (p) {
        return [p.symbol, p.qty, money(p.entry_price, 5), money(p.stop, 5), money(p.target, 5),
          money(p.mark, 5), '<span class="' + cls(p.unrealized) + '">' + signed(p.unrealized) + '</span>',
          p.bars_held];
      })) : '<div class="empty">لا توجد صفقات مفتوحة الآن.</div>';

    var journal = snap.journal || [];
    document.getElementById("journalHint").textContent =
      "المعروض " + journal.length + " من " + ((snap.counts || {}).journal_total || journal.length) + " صفقة";
    document.getElementById("journal").innerHTML = journal.length ? table(
      ["#", "الرمز", "النوع", "الكمية", "دخول", "خروج", "صافي بعد التكاليف", "R", "سبب الإغلاق"],
      journal.map(function (t) {
        return [t.trade_id, t.symbol, setupAr(t.setup_type), t.qty,
          money(t.entry_price, 5) + "<br><span class='dim' style='font-size:11px'>" + esc(t.entry_ts) + "</span>",
          money(t.exit_price, 5) + "<br><span class='dim' style='font-size:11px'>" + esc(t.exit_ts) + "</span>",
          '<span class="' + cls(t.net_pnl) + '">' + signed(t.net_pnl) + '</span>',
          money(t.r_multiple, 2), esc(EXIT_AR[t.exit_reason] || setupAr(t.exit_reason))];
      })) : '<div class="empty">لا توجد صفقات مغلقة بعد.</div>';

    var rej = snap.rejections || [];
    document.getElementById("rejHint").textContent =
      "المعروض " + rej.length + " من " + ((snap.counts || {}).rejections_total || rej.length);
    document.getElementById("rejections").innerHTML = rej.length ? table(
      ["الوقت", "الرمز", "المرحلة", "السبب"],
      rej.map(function (r) {
        return [esc(r.ts), esc(r.symbol), '<span class="pill">' + esc(r.stage) + '</span>', esc(r.reason)];
      })) : '<div class="empty">لا توجد إعدادات مرفوضة.</div>';

    var learn = snap.learn || {};
    var obs = (learn.observations || []).map(function (x) { return "<li>" + esc(x) + "</li>"; }).join("");
    var hyp = (learn.hypotheses || []).map(function (x) { return "<li>" + esc(x) + "</li>"; }).join("");
    document.getElementById("learn").innerHTML =
      (obs ? "<div><strong>وقائع من السجل</strong><ul>" + obs + "</ul></div>" : '<div class="empty">لا توجد وقائع بعد.</div>') +
      (hyp ? "<div><strong>فرضيات تحتاج اختبارًا</strong><ul>" + hyp + "</ul></div>" : "") +
      '<div class="note">' + esc(learn.note || "") + "</div>";

    var imp = snap.improve || {};
    if (imp.status === "PROPOSAL") {
      var changeText = Object.keys(imp.set || {}).map(function (k) {
        return esc(k) + ": " + esc(imp.from) + " ← " + esc(imp.to);
      }).join(" · ");
      document.getElementById("improve").innerHTML =
        "<div><strong>" + esc(imp.title) + "</strong></div>" +
        '<div class="note">' + esc(changeText) + "</div>" +
        "<div>" + esc(imp.rationale) + "</div>" +
        '<div class="note">' + esc(imp.evidence) + "</div>" +
        '<div class="note amber">القبول قرار بشري: راجع المقارنة أدناه قبل أي تطبيق.</div>' +
        '<button id="btnAccept" style="margin-top:8px">قبول التعديل بعد المراجعة</button>';
      var acc = document.getElementById("btnAccept");
      if (acc) acc.onclick = function () { control("accept_improve"); };
    } else {
      document.getElementById("improve").innerHTML =
        '<div class="empty">' + esc(imp.reason || "لا مقترح الآن.") + "</div>";
    }

    var r = snap.research || {};
    if (r.ok) {
      var b = r.baseline || {}, c = r.candidate || {};
      var rows = [
        ["صافي النتيجة بعد التكاليف", money(b.net_pnl) + " $", money(c.net_pnl) + " $"],
        ["عدد الصفقات", String(b.trades || 0), String(c.trades || 0)],
        ["نسبة الربح", money(b.win_rate, 1) + "%", money(c.win_rate, 1) + "%"],
        ["معامل الربح", b.profit_factor == null ? "-" : money(b.profit_factor, 2),
          c.profit_factor == null ? "-" : money(c.profit_factor, 2)],
        ["أقصى تراجع", money(b.max_drawdown_pct, 2) + "%", money(c.max_drawdown_pct, 2) + "%"],
        ["التكاليف", money(b.fees_paid) + " $", money(c.fees_paid) + " $"],
      ];
      var html = '<div class="note">نافذة التحقق: ' + esc(r.segment.start) + " إلى " + esc(r.segment.end) +
        " · " + r.segment.bars + " شمعة · " + esc(r.sealed_test.note) + "</div>";
      html += "<table><thead><tr><th>المقياس</th><th>الأساس</th><th>المقترح</th></tr></thead><tbody>";
      rows.forEach(function (row) {
        html += "<tr><td>" + row[0] + '</td><td class="num">' + row[1] + '</td><td class="num">' + row[2] + "</td></tr>";
      });
      html += "</tbody></table>";
      html += '<div class="note ' + (r.delta_net_pnl > 0 ? "pos" : "neg") + '">' + esc(r.verdict) +
        " — الفرق في صافي النتيجة: " + signed(r.delta_net_pnl) + " $. " + esc(r.evidence) + "</div>";
      document.getElementById("research").innerHTML = html;
    } else {
      document.getElementById("research").innerHTML =
        '<div class="empty">' + esc(r.error || "لم تُجرَ المقارنة بعد.") + "</div>";
    }

    var data = snap.data || {};
    var cfg = snap.config || {};
    var win = snap.window || {};
    var winLine = win.start
      ? "النافذة المعروضة: " + esc(win.start) + " إلى " + esc(win.end) + " · " + esc(win.bars) +
        " شمعة من أصل " + esc(win.source_total_bars) + " (تبدأ من الشمعة " +
        (Number(win.offset_bars || 0) + 1) + ") · الملف: " + esc(win.source || "")
      : "";
    document.getElementById("footer").innerHTML =
      (winLine ? winLine + "<br>" : "") +
      "البيانات: " + esc((data.symbols || []).join("، ")) + " · " + (data.bars || 0) +
      " شمعة · " + esc(data.first_ts || "") + " إلى " + esc(data.last_ts || "") +
      " · فجوات: " + (data.gaps || 0) + "<br>" +
      "إعدادات الاستراتيجية: نسخة " + esc((cfg.strategy || {}).version) +
      " · حدود المخاطر: نسخة " + esc((cfg.risk || {}).version) +
      " · صحة الإعدادات: " + (cfg.valid ? "صالحة" : "غير صالحة") +
      "<br>هذه الصفحة تعرض نسخة ثابتة من حالة المحرك، وتتحدث تلقائيًا عند نشر لقطة جديدة.";

    var info = (winLine ? winLine + "<br>" : "") +
      "التقدم: " + (run.progress_pct || 0) + "% · " + (run.cursor || 0) + " / " +
      (run.total_bars || 0) + " شمعة · آخر شمعة في المحاكاة: " + esc(run.now || "");
    if ((run.errors || []).length) info += " · أخطاء: " + esc(run.errors.join(" | "));
    document.getElementById("runInfo").innerHTML = info;
  }

  function table(headers, rows) {
    var h = headers.map(function (x) { return "<th>" + x + "</th>"; }).join("");
    var b = rows.map(function (r) {
      return "<tr>" + r.map(function (c, i) {
        return "<td class=\"" + (typeof c === "number" ? "num" : "") + "\">" + c + "</td>";
      }).join("") + "</tr>";
    }).join("");
    return "<table><thead><tr>" + h + "</tr></thead><tbody>" + b + "</tbody></table>";
  }

  function renderChart(curve, start) {
    var host = document.getElementById("chart");
    if (!curve.length) { host.innerHTML = '<div class="empty">لا توجد نقاط بعد.</div>'; return; }
    var w = 640, h = 200, pad = 8;
    var vals = curve.map(function (p) { return Number(p[1]); });
    var min = Math.min.apply(null, vals.concat([start]));
    var max = Math.max.apply(null, vals.concat([start]));
    var span = Math.max(1e-6, max - min);
    var pts = vals.map(function (v, i) {
      var x = pad + (w - 2 * pad) * (vals.length === 1 ? 0 : i / (vals.length - 1));
      var y = h - pad - (h - 2 * pad) * ((v - min) / span);
      return [x, y];
    });
    var line = pts.map(function (p) { return p[0].toFixed(1) + "," + p[1].toFixed(1); }).join(" ");
    var area = line + " " + pts[pts.length - 1][0].toFixed(1) + "," + (h - pad) + " " +
      pts[0][0].toFixed(1) + "," + (h - pad);
    var zeroY = h - pad - (h - 2 * pad) * ((start - min) / span);
    var up = vals[vals.length - 1] >= start;
    var stroke = up ? "#34d399" : "#f87171";
    host.innerHTML =
      '<svg viewBox="0 0 ' + w + " " + h + '" width="100%" height="' + h + '" preserveAspectRatio="none">' +
      '<defs><linearGradient id="g" x1="0" y1="0" x2="0" y2="1">' +
      '<stop offset="0%" stop-color="' + stroke + '" stop-opacity="0.35"/>' +
      '<stop offset="100%" stop-color="' + stroke + '" stop-opacity="0"/></linearGradient></defs>' +
      '<line x1="0" y1="' + zeroY.toFixed(1) + '" x2="' + w + '" y2="' + zeroY.toFixed(1) +
      '" stroke="#26314f" stroke-dasharray="4 4"/>' +
      '<polygon points="' + area + '" fill="url(#g)"/>' +
      '<polyline points="' + line + '" fill="none" stroke="' + stroke + '" stroke-width="2"/></svg>' +
      '<div class="note" style="display:flex;justify-content:space-between">' +
      '<span>أعلى: ' + money(max) + " $</span><span>أدنى: " + money(min) + " $</span></div>";
    document.getElementById("curveHint").textContent = curve.length + " نقطة";
  }

  function load() {
    var url = "snapshot.json?t=" + Date.now();
    fetch(url, { cache: "no-store" }).then(function (r) {
      if (!r.ok) throw new Error("HTTP " + r.status);
      return r.json();
    }).then(function (snap) {
      render(snap);
    }).catch(function (err) {
      document.getElementById("kpis").innerHTML =
        '<div class="card"><div class="label">تعذر تحميل اللقطة</div>' +
        '<div class="sub">' + esc(err.message) + " — تأكد من وجود ملف snapshot.json بجوار الصفحة.</div></div>";
    });
  }

  function control(action) {
    if (controlAvailable === false) return;
    fetch("api/control", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ action: action })
    }).then(function (r) {
      if (!r.ok) throw new Error("HTTP " + r.status);
      controlAvailable = true;
      document.getElementById("ctrlNote").textContent = "تم إرسال الأمر إلى المحرك.";
      load();
    }).catch(function () {
      controlAvailable = false;
      ["btnRun", "btnPause", "btnStep", "btnReset"].forEach(function (id) {
        document.getElementById(id).disabled = true;
      });
      document.getElementById("ctrlNote").textContent =
        "هذه نسخة عرض ثابتة: أزرار التحكم تعمل في النسخة المحلية فقط، والحالة المعروضة هي حالة المحرك عند آخر لقطة.";
    });
  }

  document.getElementById("btnRun").onclick = function () { control("run"); };
  document.getElementById("btnPause").onclick = function () { control("pause"); };
  document.getElementById("btnStep").onclick = function () { control("step"); };
  document.getElementById("btnReset").onclick = function () { control("reset"); };
  document.getElementById("btnExport").onclick = function () {
    if (!state) return;
    var cols = ["trade_id", "symbol", "setup_type", "qty", "entry_ts", "entry_price", "exit_ts",
      "exit_price", "gross_pnl", "fees", "net_pnl", "r_multiple", "exit_reason", "bars_held"];
    var out = [cols.join(",")];
    (state.journal || []).slice().reverse().forEach(function (t) {
      out.push(cols.map(function (c) {
        var v = t[c] == null ? "" : String(t[c]).replace(/"/g, '""');
        return /[",]/.test(v) ? '"' + v + '"' : v;
      }).join(","));
    });
    var blob = new Blob(["\ufeff" + out.join("\n")], { type: "text/csv;charset=utf-8" });
    var a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = "project-double-journal.csv";
    a.click();
  };

  load();
  setInterval(load, 60000);
  control("noop");
})();
