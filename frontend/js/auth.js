// ============================================================
// Auth helpers
// ============================================================

async function signUpUser(email, password, fullName) {
    const { data, error } = await window.supabaseClient.auth.signUp({
        email,
        password,
        options: { data: { full_name: fullName } }
    });
    if (error) throw error;
    return data;
}

async function signInUser(email, password) {
    const { data, error } = await window.supabaseClient.auth.signInWithPassword({ email, password });
    if (error) throw error;
    return data;
}

async function signOutUser() {
    await window.supabaseClient.auth.signOut();
    window.location.href = "login.html";
}

async function getCurrentSession() {
    const { data, error } = await window.supabaseClient.auth.getSession();
    if (error) return null;
    return data.session;
}

async function getCurrentUser() {
    const session = await getCurrentSession();
    return session ? session.user : null;
}

async function requireAuth() {
    const session = await getCurrentSession();
    if (!session) {
        window.location.href = "login.html";
        return null;
    }
    return session;
}

async function redirectIfLoggedIn() {
    const session = await getCurrentSession();
    if (session) window.location.href = "dashboard.html";
}
