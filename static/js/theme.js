(() => {
    const root = document.documentElement;
    const themeKey = "smartattend-theme";

    const applyTheme = (theme, persist = false) => {
        root.dataset.theme = theme;
        document.querySelectorAll("[data-theme-toggle]").forEach((button) => {
            button.setAttribute("aria-pressed", String(theme === "dark"));
            button.setAttribute("aria-label", theme === "dark" ? "Switch to light mode" : "Switch to dark mode");
        });
        if (persist) {
            try {
                localStorage.setItem(themeKey, theme);
            } catch (error) {}
        }
    };

    applyTheme(root.dataset.theme === "dark" ? "dark" : "light");

    document.querySelectorAll("[data-theme-toggle]").forEach((button) => {
        button.addEventListener("click", () => {
            applyTheme(root.dataset.theme === "dark" ? "light" : "dark", true);
        });
    });

    const confirmForms = document.querySelectorAll("form[data-theme-confirm]");
    if (confirmForms.length) {
        const dialog = document.createElement("dialog");
        dialog.className = "theme-confirm-dialog";
        dialog.setAttribute("aria-labelledby", "theme-confirm-title");
        dialog.innerHTML = `
            <h2 id="theme-confirm-title">Please confirm</h2>
            <p data-theme-confirm-message></p>
            <div class="theme-confirm-actions">
                <button class="theme-confirm-cancel" type="button" data-theme-confirm-cancel>Cancel</button>
                <button class="theme-confirm-accept" type="button" data-theme-confirm-accept>Continue</button>
            </div>
        `;
        document.body.append(dialog);

        const message = dialog.querySelector("[data-theme-confirm-message]");
        const cancelButton = dialog.querySelector("[data-theme-confirm-cancel]");
        const acceptButton = dialog.querySelector("[data-theme-confirm-accept]");
        let pendingForm = null;

        dialog.addEventListener("close", () => {
            pendingForm = null;
        });

        dialog.addEventListener("keydown", (event) => {
            if (event.key === "Escape") {
                event.preventDefault();
                dialog.close();
            }
        });

        document.addEventListener("submit", (event) => {
            const form = event.target;
            if (!(form instanceof HTMLFormElement) || !form.dataset.themeConfirm) {
                return;
            }
            if (form.dataset.themeConfirmed === "true") {
                delete form.dataset.themeConfirmed;
                return;
            }

            event.preventDefault();
            pendingForm = form;
            message.textContent = form.dataset.themeConfirm;
            dialog.showModal();
            cancelButton.focus();
        }, true);

        cancelButton.addEventListener("click", () => {
            pendingForm = null;
            dialog.close();
        });

        acceptButton.addEventListener("click", () => {
            if (!pendingForm) {
                return;
            }
            const form = pendingForm;
            pendingForm = null;
            form.dataset.themeConfirmed = "true";
            dialog.close();
            form.requestSubmit();
        });
    }
})();