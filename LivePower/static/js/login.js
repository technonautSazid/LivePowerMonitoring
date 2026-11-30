document.addEventListener("DOMContentLoaded", () => {
    document.querySelectorAll("[data-password-toggle]").forEach((button) => {
        const target = document.getElementById(button.dataset.target);
        if (!target) {
            return;
        }

        button.addEventListener("click", () => {
            const showPassword = target.type === "password";
            target.type = showPassword ? "text" : "password";
            button.setAttribute("aria-pressed", String(showPassword));
            button.setAttribute("aria-label", showPassword ? "Hide password" : "Show password");
            button.querySelector("i").className = showPassword ? "bi bi-eye-slash" : "bi bi-eye";
            target.focus();
        });
    });
});
