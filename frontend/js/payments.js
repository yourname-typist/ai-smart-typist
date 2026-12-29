// ============================================================
// Phase 18 — Razorpay payment integration
// ============================================================

window.processPayment = async function (planCode, amount, planName) {
    if (!planCode || !amount) {
        showToast("Invalid plan", "error");
        return;
    }

    const session = await getCurrentSession();
    if (!session) {
        showToast("Please login to upgrade", "error");
        window.location.href = "login.html";
        return;
    }

    try {
        // 1. Create order on backend
        const orderResp = await fetch(window.APP_CONFIG.API_BASE_URL + "/api/payments/create-order", {
            method: "POST",
            headers: {
                "Content-Type": "application/json",
                "Authorization": "Bearer " + session.access_token
            },
            body: JSON.stringify({ plan_code: planCode })
        });

        if (!orderResp.ok) {
            let detail = "Could not create order";
            try { const err = await orderResp.json(); detail = err.detail || detail; } catch (_) {}
            throw new Error(detail);
        }

        const order = await orderResp.json();

        // 2. Open Razorpay Checkout
        const options = {
            key: order.key_id,
            amount: order.amount,
            currency: order.currency || "INR",
            name: "AI Smart Typist",
            description: `${planName} Plan — Monthly Subscription`,
            image: window.location.origin + window.location.pathname.replace("pricing.html", "") + "assets/logo.svg",
            order_id: order.order_id,
            prefill: {
                email: order.user_email || session.user.email,
                name: order.user_name || session.user.user_metadata?.full_name || "",
            },
            notes: {
                plan_code: planCode,
                user_id: session.user.id,
            },
            theme: {
                color: "#0a3d62"
            },
            handler: async function (response) {
                // Success callback — verify on backend
                try {
                    const verifyResp = await fetch(window.APP_CONFIG.API_BASE_URL + "/api/payments/verify", {
                        method: "POST",
                        headers: {
                            "Content-Type": "application/json",
                            "Authorization": "Bearer " + session.access_token
                        },
                        body: JSON.stringify({
                            razorpay_order_id: response.razorpay_order_id,
                            razorpay_payment_id: response.razorpay_payment_id,
                            razorpay_signature: response.razorpay_signature,
                            plan_code: planCode
                        })
                    });

                    if (verifyResp.ok) {
                        showToast(`🎉 ${planName} plan activated! Redirecting...`, "success");
                        setTimeout(() => {
                            window.location.href = "dashboard.html";
                        }, 2000);
                    } else {
                        let detail = "Verification failed";
                        try { const err = await verifyResp.json(); detail = err.detail || detail; } catch (_) {}
                        showToast("Payment received but verification pending. Please wait 1-2 min and refresh.", "info");
                        setTimeout(() => { window.location.href = "dashboard.html"; }, 3000);
                    }
                } catch (err) {
                    console.error("Verify error:", err);
                    showToast("Payment received! Dashboard will update shortly.", "info");
                    setTimeout(() => { window.location.href = "dashboard.html"; }, 3000);
                }
            },
            modal: {
                ondismiss: function () {
                    showToast("Payment cancelled", "info");
                }
            }
        };

        if (typeof Razorpay === "undefined") {
            throw new Error("Razorpay script not loaded. Refresh and try again.");
        }

        const rzp = new Razorpay(options);
        rzp.on("payment.failed", function (response) {
            console.error("Payment failed:", response.error);
            showToast(`Payment failed: ${response.error.description || "Unknown error"}`, "error");
        });
        rzp.open();

    } catch (err) {
        console.error("Payment error:", err);
        showToast("Payment failed: " + err.message, "error");
    }
};
