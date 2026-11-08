(() => {
    document.querySelectorAll('input[type="password"]').forEach((input, index) => {
        if (input.parentElement && input.parentElement.classList.contains("password-toggle-field")) {
            return;
        }

        const wrapper = document.createElement("span");
        wrapper.className = "password-toggle-field";
        input.parentNode.insertBefore(wrapper, input);
        wrapper.append(input);

        if (!input.id) {
            let id = `password-toggle-${index + 1}`;
            while (document.getElementById(id)) {
                id = `${id}-field`;
            }
            input.id = id;
        }

        const button = document.createElement("button");
        button.className = "password-visibility-toggle";
        button.type = "button";
        button.setAttribute("aria-label", "Show password");
        button.setAttribute("aria-controls", input.id);
        button.setAttribute("aria-pressed", "false");
        button.title = "Show password";
        button.innerHTML = `
            <svg class="password-toggle-eye" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                <path d="M2 12s3.6-7 10-7 10 7 10 7-3.6 7-10 7S2 12 2 12Z"></path>
                <circle cx="12" cy="12" r="3"></circle>
            </svg>
            <svg class="password-toggle-eye-off" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                <path d="m3 3 18 18"></path>
                <path d="M10.6 10.6a2 2 0 0 0 2.8 2.8"></path>
                <path d="M9.9 5.2A10.7 10.7 0 0 1 12 5c6.4 0 10 7 10 7a16 16 0 0 1-3.1 3.9"></path>
                <path d="M6.6 6.6C3.6 8.4 2 12 2 12s3.6 7 10 7a10.7 10.7 0 0 0 4.1-.8"></path>
            </svg>
        `;

        button.addEventListener("click", (event) => {
            event.preventDefault();
            const visible = input.type === "password";
            input.type = visible ? "text" : "password";
            button.setAttribute("aria-label", visible ? "Hide password" : "Show password");
            button.setAttribute("aria-pressed", String(visible));
            button.title = visible ? "Hide password" : "Show password";
        });

        wrapper.append(button);
    });
})();
