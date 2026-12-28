// ============================================================
// Upload helper — supports single PDF/image OR multiple images
// ============================================================

window.uploadDocument = async function (files, session) {
    const fileArr = Array.isArray(files) ? files : [files];

    const formData = new FormData();
    for (const f of fileArr) {
        formData.append("files", f);
    }

    const resp = await fetch(window.APP_CONFIG.API_BASE_URL + "/api/upload", {
        method: "POST",
        headers: {
            "Authorization": "Bearer " + session.access_token
        },
        body: formData
    });

    if (!resp.ok) {
        let detail = "Upload failed";
        try {
            const err = await resp.json();
            detail = err.detail || detail;
        } catch (_) {}
        throw new Error(detail);
    }

    return await resp.json();
};
