// ============================================================
// Process helper — Phase 11c + 12a + 12b.2 (Copy helpers)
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
// Render structured blocks page-wise (with tabs + copy bar)
// ============================================================

window.renderPreviewBlocks = function (pages) {
    // Save globals for copy helpers
    window.__currentPagesData = pages || [];
    window.__currentPageNumber = 1;

    const area = document.getElementById("previewArea");
    if (!area) return;

    if (!pages || pages.length === 0) {
        area.innerHTML = "<div class='empty-state'><p>No text extracted.</p></div>";
        return;
    }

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

    let pagesHtml = "";
    for (const page of pages) {
        const hidden = page.page_number === 1 ? "" : "display:none;";
        let content = "";

        if (!page.blocks || page.blocks.length === 0) {
            content = `<p style="color:#94a3b8;">(empty page)</p>`;
        } else {
            for (const block of page.blocks) {
                const align = block.alignment || "left";
                const alignStyle = `text-align:${align};`;

                if (block.type === "heading") {
                    const level = block.level || 2;
                    const size = level === 1 ? "1.5rem" : level === 2 ? "1.2rem" : "1.05rem";
                    const weight = level === 1 ? "700" : "600";
                    const runsHtml = renderRuns(block.runs || []);
                    content += `<h${Math.min(level, 6)} style="font-size:${size}; font-weight:${weight}; margin:0.6rem 0 0.4rem; ${alignStyle}">${runsHtml}</h${Math.min(level, 6)}>`;

                } else if (block.type === "list" || block.type === "list_item") {
                    const items = block.items || [];
                    const style = block.list_style || "unordered";
                    const tag = style === "ordered" ? "ol" : "ul";
                    let listHtml = `<${tag} style="margin:0.3rem 0 0.6rem 1.6rem; ${alignStyle}">`;
                    for (const item of items) {
                        listHtml += `<li style="margin:0.15rem 0;">${highlightUncertain(escapeHtml(item))}</li>`;
                    }
                    listHtml += `</${tag}>`;
                    content += listHtml;

                } else if (block.type === "table") {
                    const rows = block.rows || [];
                    content += `<table style="border-collapse:collapse; width:100%; margin:0.5rem 0;">`;
                    for (const row of rows) {
                        content += "<tr>";
                        for (const cell of row) {
                            content += `<td style="border:1px solid #cbd5e1; padding:6px;">${highlightUncertain(escapeHtml(cell))}</td>`;
                        }
                        content += "</tr>";
                    }
                    content += `</table>`;

                } else {
                    const runsHtml = renderRuns(block.runs || []);
                    content += `<p style="margin:0.4rem 0; line-height:1.55; ${alignStyle}">${runsHtml}</p>`;
                }
            }
        }

        pagesHtml += `<div class="page-content" id="page-${page.page_number}" style="${hidden}">${content}</div>`;
    }

    area.innerHTML = copyBar + tabsHtml + `<div class="pages-container">${pagesHtml}</div>`;

    if (isMulti) {
        const firstTab = area.querySelector(".page-tab");
        if (firstTab) firstTab.classList.add("active");
    }
};

function renderRuns(runs) {
    return (runs || []).map(r => {
        let t = escapeHtml(r.text || "");
        t = highlightUncertain(t);
        if (r.bold) t = `<strong>${t}</strong>`;
        if (r.italic) t = `<em>${t}</em>`;
        if (r.underline) t = `<u>${t}</u>`;
        return t;
    }).join("");
}

window.showPage = function (pageNumber) {
    window.__currentPageNumber = pageNumber;
    document.querySelectorAll(".page-content").forEach(el => el.style.display = "none");
    document.querySelectorAll(".page-tab").forEach(el => el.classList.remove("active"));
    const el = document.getElementById("page-" + pageNumber);
    if (el) el.style.display = "block";
    const tab = document.querySelector(`.page-tab[data-page="${pageNumber}"]`);
    if (tab) tab.classList.add("active");
};

function escapeHtml(s) {
    return (s || "")
        .replace(/&/g, "&amp;")
        .replace(/</g, "&lt;")
        .replace(/>/g, "&gt;");
}

function highlightUncertain(s) {
    return s.replace(/\[\?(.+?)\?\]/g, '<mark style="background:#fef08a;">$1</mark>');
}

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

// ============================================================
// Phase 12b.2 — Copy helpers
// ============================================================

/**
 * Copy text to clipboard (works on mobile + desktop).
 */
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

/**
 * Copy the currently visible page's plain text.
 */
window.copyCurrentPage = async function () {
    const pages = window.__currentPagesData || [];
    const activePageNum = window.__currentPageNumber || 1;
    const page = pages.find(p => p.page_number === activePageNum);
    if (!page) {
        if (typeof showToast === "function") showToast("No page data to copy", "error");
        return;
    }
    const text = page.plain_text || "";
    const ok = await window.copyTextToClipboard(text);
    if (typeof showToast === "function") {
        if (ok) showToast(`Page ${activePageNum} copied!`, "success");
        else showToast("Copy failed", "error");
    }
};

/**
 * Copy ALL pages' text combined (with page headers when multi-page).
 */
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
            combined += `\n===== Page ${p.page_number} =====\n\n`;
        }
        combined += (p.plain_text || "") + "\n";
    }
    combined = combined.trim();

    const ok = await window.copyTextToClipboard(combined);
    if (typeof showToast === "function") {
        if (ok) showToast(`All ${pages.length} page(s) copied!`, "success");
        else showToast("Copy failed", "error");
    }
};
