// ============================================================
// Upload helper — sends file to backend /api/upload
// ============================================================

window.uploadDocument = async function (file, session) {
    const formData = new FormData();
    formData.append("file", file);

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
