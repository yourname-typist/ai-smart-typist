// ============================================================
// Process helper — Phase 21 + MS Word-like page preview
// ============================================================

window.processUploadedDocument = async function (documentId, mode, language, session) {
    const resp = await fetch(window.APP_CONFIG.API_BASE_URL + "/api/process", {
        method: "POST",
        headers: {
            "Content-Type": "application/json",
            "Authorization": "Bearer " + session.access_token
        },
        body: JSON.stringify({
            document_id: documentId,
            mode: mode,
            language: language
        })
    });

    if (!resp.ok) {
        let detail = "Processing failed";
        try {
            const err = await resp.json();
            detail = err.detail || detail;
        } catch (_) {}
        throw new Error(detail);
    }

    return await resp.json();
};

window.pollJob = async function (jobId, session, onProgress, maxWaitMs = 15 * 60 * 1000) {
    const start = Date.now();
    while (true) {
        if (Date.now() - start > maxWaitMs) {
            throw new Error("Processing timed out (15 minutes)");
        }

        const resp = await fetch(window.APP_CONFIG.API_BASE_URL + "/api/jobs/" + jobId, {
            headers: { "Authorization": "Bearer " + session.access_token }
        });
        if (!resp.ok) throw new Error("Could not poll job status");
        const job = await resp.json();

        if (onProgress) {
            try { await onProgress(job); } catch (_) {}
        }

        if (job.status === "completed") return job;
        if (job.status === "failed") throw new Error(job.error || "Job failed");

        await new Promise(r => setTimeout(r, 3000));
    }
};

window.fetchResult = async function (documentId, session) {
    const resp = await fetch(window.APP_CONFIG.API_BASE_URL + "/api/result/" + documentId, {
        headers: { "Authorization": "Bearer " + session.access_token }
    });
    if (!resp.ok) throw new Error("Could not fetch results");
    return await resp.json();
};

// ============================================================
// Render HTML pages with tabs + MS Word-like page shadow + zoom
// ============================================================

window.renderPreviewBlocks = function (pages) {
    window.__currentPagesData = pages || [];
    window.__currentPageNumber = 1;

    const area = document.getElementById("previewArea");
    if (!area) return;

    const toolbar = document.getElementById("previewToolbar");

    if (!pages || pages.length === 0) {
        area.innerHTML = "<div class='empty-state'><p>No text extracted.</p></div>";
        if (toolbar) toolbar.style.display = "none";
        return;
    }

    if (toolbar) toolbar.style.display = "flex";

    // ===== Copy bar =====
    let copyBar = "";
    if (pages.length > 1) {
        copyBar = `
            <div class="copy-bar">
                <button class="btn-copy-all" onclick="copyAllPages()">📋 Copy All Pages</button>
                <button class="btn-copy-page" onclick="copyCurrentPage()">📋 Copy This Page</button>
            </div>`;
    } else {
        copyBar = `
            <div class="copy-bar">
                <button class="btn-copy-all" onclick="copyCurrentPage()">📋 Copy Page</button>
            </div>`;
    }

    const isMulti = pages.length > 1;

    let tabsHtml = "";
    if (isMulti) {
        tabsHtml = `<div class="page-tabs">`;
        for (const p of pages) {
            tabsHtml += `<button class="page-tab" data-page="${p.page_number}" onclick="showPage(${p.page_number})">Page ${p.page_number}</button>`;
        }
        tabsHtml += `</div>`;
    }

    // ===== Page content with paper-like wrapper =====
    let pagesHtml = "";
    for (const page of pages) {
        const hidden = page.page_number === 1 ? "" : "display:none;";
        const html = page.html || "";
        const safeHtml = html.replace(/<script[^>]*>[\s\S]*?<\/script>/gi, "");

        const content = safeHtml
            ? `<div class="html-content">${safeHtml}</div>`
            : `<p style="color:#94a3b8;">(empty page)</p>`;

        // Paper-like page container with shadow
        pagesHtml += `
            <div class="page-content" id="page-${page.page_number}" style="${hidden}">
                <div class="page-paper">
                    ${content}
                </div>
            </div>
        `;
    }

    // ===== Zoom controls =====
    const zoomBar = `
        <div class="zoom-controls" id="zoomControls">
            <button class="zoom-btn" onclick="zoomOut()" title="Zoom out">−</button>
            <button class="zoom-btn zoom-percent" id="zoomPercentBtn" onclick="toggleZoomDropdown()">70%</button>
            <button class="zoom-btn" onclick="zoomIn()" title="Zoom in">+</button>
            <button class="zoom-btn zoom-fit" onclick="zoomFit()" title="Fit to screen">⤢ Fit</button>
            <div class="zoom-dropdown" id="zoomDropdown" style="display:none;">
                <div onclick="setZoom(50)">50%</div>
                <div onclick="setZoom(60)">60%</div>
                <div onclick="setZoom(70)">70%</div>
                <div onclick="setZoom(80)">80%</div>
                <div onclick="setZoom(90)">90%</div>
                <div onclick="setZoom(100)">100%</div>
                <div onclick="setZoom(125)">125%</div>
                <div onclick="setZoom(150)">150%</div>
            </div>
        </div>
    `;

    area.innerHTML = copyBar + tabsHtml + `<div class="pages-container">${pagesHtml}</div>` + zoomBar;

    if (isMulti) {
        const firstTab = area.querySelector(".page-tab");
        if (firstTab) firstTab.classList.add("active");
    }

    // Initialize zoom (default 70%)
    if (!window.__currentZoom) window.__currentZoom = 70;
    applyZoom(window.__currentZoom);
};

window.showPage = function (pageNumber) {
    window.__currentPageNumber = pageNumber;
    document.querySelectorAll(".page-content").forEach(el => el.style.display = "none");
    document.querySelectorAll(".page-tab").forEach(el => el.classList.remove("active"));
    const el = document.getElementById("page-" + pageNumber);
    if (el) el.style.display = "block";
    const tab = document.querySelector(`.page-tab[data-page="${pageNumber}"]`);
    if (tab) tab.classList.add("active");

    // Reset scroll to top
    const pagesContainer = document.querySelector(".pages-container");
    if (pagesContainer) pagesContainer.scrollTop = 0;
};

// ============================================================
// Zoom controls (MS Word-like)
// ============================================================

window.__currentZoom = 70;

window.setZoom = function (percent) {
    if (percent < 30) percent = 30;
    if (percent > 200) percent = 200;
    window.__currentZoom = percent;
    applyZoom(percent);
    // Close dropdown
    const dd = document.getElementById("zoomDropdown");
    if (dd) dd.style.display = "none";
};

window.applyZoom = function (percent) {
    const papers = document.querySelectorAll(".page-paper");
    papers.forEach(paper => {
        paper.style.zoom = (percent / 100);
        paper.style.transform = `scale(${percent / 100})`;
        paper.style.transformOrigin = "top center";
    });

    // Better: use zoom CSS (Chrome, Edge, Safari) — fallback transform for Firefox
    const percentBtn = document.getElementById("zoomPercentBtn");
    if (percentBtn) percentBtn.textContent = percent + "%";
};

window.zoomIn = function () {
    const steps = [50, 60, 70, 80, 90, 100, 125, 150, 175, 200];
    const current = window.__currentZoom || 70;
    const next = steps.find(s => s > current) || 200;
    setZoom(next);
};

window.zoomOut = function () {
    const steps = [200, 175, 150, 125, 100, 90, 80, 70, 60, 50, 40, 30];
    const current = window.__currentZoom || 70;
    const prev = steps.find(s => s < current) || 30;
    setZoom(prev);
};

window.zoomFit = function () {
    // Auto-fit: calculate based on container width
    const container = document.querySelector(".pages-container");
    if (!container) return;
    const containerWidth = container.clientWidth - 40; // padding
    const paperWidth = 820; // approx A4 paper width in px
    const fitPercent = Math.floor((containerWidth / paperWidth) * 100);
    setZoom(Math.max(40, Math.min(100, fitPercent)));
};

window.toggleZoomDropdown = function () {
    const dd = document.getElementById("zoomDropdown");
    if (!dd) return;
    dd.style.display = dd.style.display === "none" ? "block" : "none";
};

// Close zoom dropdown on outside click
document.addEventListener("click", function (e) {
    const dd = document.getElementById("zoomDropdown");
    if (!dd) return;
    const zoomControls = document.getElementById("zoomControls");
    if (zoomControls && !zoomControls.contains(e.target)) {
        dd.style.display = "none";
    }
});

// ============================================================
// Phase 12a — Live Sync helpers
// ============================================================

window.fetchRecentDocuments = async function (session) {
    const resp = await fetch(window.APP_CONFIG.API_BASE_URL + "/api/documents", {
        headers: { "Authorization": "Bearer " + session.access_token }
    });
    if (!resp.ok) throw new Error("Could not fetch documents");
    return await resp.json();
};

window.startLiveSync = function (session, onUpdate, intervalMs = 5000) {
    let lastSignature = "";
    let stopped = false;
    let timer = null;

    async function tick() {
        if (stopped) return;
        try {
            const data = await window.fetchRecentDocuments(session);
            const docs = data.documents || [];

            const sig = docs.map(d =>
                d.document_id + ":" + d.status + ":" + (d.pages ? d.pages.length : 0)
            ).join("|");

            if (sig !== lastSignature) {
                lastSignature = sig;
                try { await onUpdate(docs); } catch (_) {}
            }
        } catch (e) {
            // silent
        }
        if (!stopped) {
            timer = setTimeout(tick, intervalMs);
        }
    }

    tick();

    return function stop() {
        stopped = true;
        if (timer) clearTimeout(timer);
    };
};

window.renderSessionsList = function (docs, activeDocId) {
    const listDiv = document.getElementById("sessionList");
    if (!listDiv) return;

    if (!docs || docs.length === 0) {
        listDiv.innerHTML = `<div class="session-empty">No sessions yet.<br/>Upload a document to create one.</div>`;
        return;
    }

    let html = "";
    for (const doc of docs) {
        const isActive = doc.document_id === activeDocId;
        const status = doc.status || "uploaded";
        const title = doc.filename || "Untitled";
        const pages = doc.pages ? doc.pages.length : 0;
        const total = doc.page_count || pages;

        html += `
            <div class="session-item ${isActive ? "active" : ""}"
                 onclick="openSession('${doc.document_id}')">
                <div class="session-title">${escapeHtml(title)}</div>
                <div class="session-meta">
                    <span>${pages}/${total} pages</span>
                    <span class="session-status-badge ${status}">${status}</span>
                </div>
            </div>
        `;
    }
    listDiv.innerHTML = html;
};

function escapeHtml(s) {
    return (s || "")
        .replace(/&/g, "&amp;")
        .replace(/</g, "&lt;")
        .replace(/>/g, "&gt;");
}

// ============================================================
// Copy helpers
// ============================================================

window.copyHtmlToClipboard = async function (html) {
    if (!html) return false;

    try {
        if (navigator.clipboard && window.ClipboardItem && window.isSecureContext) {
            const plainText = html.replace(/<[^>]+>/g, " ").replace(/\s+/g, " ").trim();
            const blobHtml = new Blob([html], { type: "text/html" });
            const blobText = new Blob([plainText], { type: "text/plain" });
            const item = new ClipboardItem({
                "text/html": blobHtml,
                "text/plain": blobText
            });
            await navigator.clipboard.write([item]);
            return true;
        }
    } catch (e) {
        // fallback
    }

    try {
        const container = document.createElement("div");
        container.contentEditable = "true";
        container.style.position = "fixed";
        container.style.left = "-9999px";
        container.style.top = "0";
        container.innerHTML = html;
        document.body.appendChild(container);

        const range = document.createRange();
        range.selectNodeContents(container);
        const sel = window.getSelection();
        sel.removeAllRanges();
        sel.addRange(range);

        const ok = document.execCommand("copy");
        document.body.removeChild(container);
        return ok;
    } catch (e) {
        return false;
    }
};

window.copyTextToClipboard = async function (text) {
    if (!text) return false;
    try {
        if (navigator.clipboard && window.isSecureContext) {
            await navigator.clipboard.writeText(text);
            return true;
        } else {
            const ta = document.createElement("textarea");
            ta.value = text;
            ta.style.position = "fixed";
            ta.style.left = "-9999px";
            document.body.appendChild(ta);
            ta.select();
            const ok = document.execCommand("copy");
            document.body.removeChild(ta);
            return ok;
        }
    } catch (e) {
        return false;
    }
};

window.copyCurrentPage = async function () {
    const pages = window.__currentPagesData || [];
    const activePageNum = window.__currentPageNumber || 1;
    const page = pages.find(p => p.page_number === activePageNum);
    if (!page) {
        if (typeof showToast === "function") showToast("No page data to copy", "error");
        return;
    }
    const html = page.html || "";
    if (!html) {
        if (typeof showToast === "function") showToast("No HTML content to copy", "error");
        return;
    }
    const ok = await window.copyHtmlToClipboard(html);
    if (typeof showToast === "function") {
        if (ok) showToast(`Page ${activePageNum} copied! Paste in MS Word for formatted text.`, "success");
        else showToast("Copy failed", "error");
    }
};

window.copyAllPages = async function () {
    const pages = window.__currentPagesData || [];
    if (!pages || pages.length === 0) {
        if (typeof showToast === "function") showToast("No data to copy", "error");
        return;
    }

    let combined = "";
    for (let i = 0; i < pages.length; i++) {
        const p = pages[i];
        if (pages.length > 1) {
            combined += `<p style="text-align:center; font-weight:bold; page-break-before: ${i > 0 ? 'always' : 'auto'};">— Page ${p.page_number} —</p>`;
        }
        combined += (p.html || "") + "\n";
    }

    const ok = await window.copyHtmlToClipboard(combined);
    if (typeof showToast === "function") {
        if (ok) showToast(`All ${pages.length} page(s) copied! Paste in MS Word for formatted text.`, "success");
        else showToast("Copy failed", "error");
    }
};
