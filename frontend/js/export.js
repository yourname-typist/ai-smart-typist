// ============================================================
// Export helpers — download DOCX / PDF
// ============================================================

window.downloadDocx = async function (mode = "a4") {
    const docId = window.__currentDocumentId || window.activeDocumentId;
    if (!docId) {
        if (typeof showToast === "function") showToast("No active document to export", "error");
        return;
    }

    const session = await getCurrentSession();
    if (!session) {
        if (typeof showToast === "function") showToast("Session expired", "error");
        return;
    }

    const btn = document.getElementById("btnDownloadDocx");
    if (btn) {
        btn.disabled = true;
        btn.textContent = "⏳ Generating DOCX...";
    }

    try {
        const resp = await fetch(window.APP_CONFIG.API_BASE_URL + "/api/export/docx", {
            method: "POST",
            headers: {
                "Content-Type": "application/json",
                "Authorization": "Bearer " + session.access_token
            },
            body: JSON.stringify({ document_id: docId, mode: mode })
        });

        if (!resp.ok) {
            let detail = "Export failed";
            try { const err = await resp.json(); detail = err.detail || detail; } catch (_) {}
            throw new Error(detail);
        }

        // Get filename from Content-Disposition
        const disposition = resp.headers.get("Content-Disposition") || "";
        let filename = "AI_Smart_Typist.docx";
        const match = disposition.match(/filename="?([^";]+)"?/i);
        if (match && match[1]) filename = match[1];

        // Download blob
        const blob = await resp.blob();
        const url = window.URL.createObjectURL(blob);
        const a = document.createElement("a");
        a.href = url;
        a.download = filename;
        document.body.appendChild(a);
        a.click();
        document.body.removeChild(a);
        window.URL.revokeObjectURL(url);

        if (typeof showToast === "function") showToast("✅ DOCX downloaded!", "success");

    } catch (err) {
        if (typeof showToast === "function") showToast("Export failed: " + err.message, "error");
    }

    if (btn) {
        btn.disabled = false;
        btn.textContent = "💾 Download DOCX";
    }
};
