(() => {
    const urlLink = document.querySelector("[data-share-url]");
    const copyButton = document.querySelector("[data-copy-link]");
    const whatsappLink = document.querySelector("[data-share-whatsapp]");
    const scopeMessage = document.querySelector("[data-share-scope]");
    const feedback = document.querySelector("[data-share-feedback]");
    const diagnostic = document.querySelector("[data-share-diagnostic]");
    const manualFallback = document.querySelector("[data-share-manual]");
    const manualInput = document.querySelector("[data-share-manual-input]");
    const selectButton = document.querySelector("[data-select-link]");

    if (!urlLink || !copyButton || !whatsappLink || !scopeMessage || !feedback || !diagnostic || !manualFallback || !manualInput || !selectButton) {
        return;
    }

    const shareUrl = new URL("/", window.location.origin).href.trim();
    const showDiagnostic = () => {
        diagnostic.textContent = `Exact clipboard payload (${shareUrl.length} characters): ${shareUrl}`;
        diagnostic.hidden = false;
        console.info("SmartAttend clipboard payload", {
            value: shareUrl,
            length: shareUrl.length,
            json: JSON.stringify(shareUrl),
        });
    };
    const hostname = window.location.hostname.toLowerCase();
    const isLocalhost = hostname === "localhost" || hostname === "127.0.0.1" || hostname === "::1";
    const privateIpv4 = hostname.match(/^(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})$/);
    const isPrivateIpv4 = privateIpv4 && (
        privateIpv4[1] === "10" ||
        (privateIpv4[1] === "192" && privateIpv4[2] === "168") ||
        (privateIpv4[1] === "172" && Number(privateIpv4[2]) >= 16 && Number(privateIpv4[2]) <= 31) ||
        (privateIpv4[1] === "169" && privateIpv4[2] === "254")
    );
    const isLocalNetwork = isPrivateIpv4 || hostname.endsWith(".local") || hostname.startsWith("fc") || hostname.startsWith("fe80:");

    urlLink.href = shareUrl;
    urlLink.textContent = shareUrl;
    manualInput.value = shareUrl;
    whatsappLink.href = `https://wa.me/?text=${encodeURIComponent(shareUrl)}`;

    if (isLocalhost) {
        scopeMessage.textContent = "Localhost address: this link opens only on this computer. For nearby devices, open SmartAttend using your computer's local-network IP.";
    } else if (isLocalNetwork) {
        scopeMessage.textContent = "Local-network address: other devices can open this link only while they are on the same Wi-Fi and this server is running. It is not a public internet link.";
    } else if (window.location.protocol === "https:") {
        scopeMessage.textContent = "Current HTTPS address. Access from other networks depends on public hosting and DNS being configured.";
    } else {
        scopeMessage.textContent = "Current site address. Public access from other networks requires public hosting and DNS; this page does not create a public link.";
    }

    const selectManualLink = () => {
        manualFallback.hidden = false;
        manualInput.focus();
        manualInput.select();
    };

    const fallbackCopy = () => {
        const temporaryInput = document.createElement("textarea");
        temporaryInput.value = shareUrl;
        temporaryInput.setAttribute("readonly", "");
        temporaryInput.style.position = "fixed";
        temporaryInput.style.opacity = "0";
        document.body.append(temporaryInput);
        temporaryInput.select();

        let copied = false;
        try {
            copied = document.execCommand("copy");
        } catch (error) {
            copied = false;
        }
        temporaryInput.remove();
        return copied;
    };

    copyButton.addEventListener("click", async () => {
        feedback.textContent = "";
        manualFallback.hidden = true;
        showDiagnostic();

        try {
            if (!navigator.clipboard || typeof navigator.clipboard.writeText !== "function") {
                throw new Error("Clipboard API unavailable in this context");
            }
            await navigator.clipboard.writeText(shareUrl);
            feedback.textContent = "Link copied successfully!";
        } catch (error) {
            if (fallbackCopy()) {
                feedback.textContent = "Link copied successfully!";
                return;
            }
            feedback.textContent = "Clipboard access is unavailable. Copy the selected link manually.";
            selectManualLink();
        }
    });

    selectButton.addEventListener("click", selectManualLink);
})();