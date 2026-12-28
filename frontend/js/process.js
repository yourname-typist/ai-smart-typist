// ============================================================
// Process helper — calls /api/process and renders preview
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

// Render structured blocks into preview HTML
window.renderPreviewBlocks = function (pages) {
    const area = document.getElementById("previewArea");
    if (!pages || pages.length === 0) {
        area.innerHTML = "<div class='empty-state'><p>No text extracted.</p></div>";
        return;
    }

    let html = "";
    for (const page of pages) {
        html += `<div style="margin-bottom:1rem;">`;
        for (const block of (page.blocks || [])) {
            if (block.type === "heading") {
                const level = block.level || 1;
                const size = level === 1 ? "1.4rem" : level === 2 ? "1.15rem" : "1rem";
                const text = (block.runs || []).map(r => r.text).join("");
                html += `<h${level} style="font-size:${size}; margin:0.5rem 0;">${escapeHtml(text)}</h${level}>`;
            } else if (block.type === "list_item") {
                html += `<ul style="margin:0.25rem 0 0.5rem 1.2rem;">`;
                for (const item of (block.items || [])) {
                    html += `<li>${escapeHtml(item)}</li>`;
                }
                html += `</ul>`;
            } else if (block.type === "table") {
                const rows = block.rows || [];
                html += `<table style="border-collapse:collapse; width:100%; margin:0.5rem 0;">`;
                for (const row of rows) {
                    html += "<tr>";
                    for (const cell of row) {
                        html += `<td style="border:1px solid #cbd5e1; padding:6px;">${escapeHtml(cell)}</td>`;
                    }
                    html += "</tr>";
                }
                html += `</table>`;
            } else {
                // paragraph
                const text = (block.runs || []).map(r => r.text).join("");
                html += `<p style="margin:0.4rem 0; line-height:1.5;">${escapeHtml(text)}</p>`;
            }
        }
        html += `</div>`;
    }

    area.innerHTML = html;
};

function escapeHtml(s) {
    return (s || "")
        .replace(/&/g, "&amp;")
        .replace(/</g, "&lt;")
        .replace(/>/g, "&gt;");
}
