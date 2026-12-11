document.addEventListener("DOMContentLoaded", () => {
    const form = document.querySelector("[data-register-cascade]");
    if (!form) {
        return;
    }

    const hqSelect = form.querySelector('[data-register-level="headquarters"]');
    const officeSelect = form.querySelector('[data-register-level="area_office"]');
    const feederSelect = form.querySelector('[data-register-level="feeder"]');
    const officeMessage = form.querySelector("[data-register-cascade-message]");
    const feederMessage = form.querySelector("[data-feeder-cascade-message]");
    const officeUrl = form.dataset.areaOfficeUrl;
    const feederUrl = form.dataset.feederUrl;

    if (!hqSelect || !officeSelect || !officeUrl) {
        return;
    }

    let officeRequestToken = 0;
    let feederRequestToken = 0;

    const resetSelect = (select, promptText) => {
        if (!select) {
            return;
        }
        const prompt = promptText || select.options[0]?.text || "Select an option";
        select.replaceChildren(new Option(prompt, ""));
        select.value = "";
        select.disabled = true;
    };

    const loadAreaOffices = async () => {
        const hqId = hqSelect.value;
        resetSelect(officeSelect, "Select an Area Office");
        if (feederSelect) {
            resetSelect(feederSelect, "Select a Feeder");
            if (feederMessage) {
                feederMessage.textContent = "";
            }
        }
        if (!hqId) {
            if (officeMessage) {
                officeMessage.textContent = "Select a Headquarters first to load its Area Offices.";
            }
            return;
        }

        const token = ++officeRequestToken;
        if (officeMessage) {
            officeMessage.textContent = "Loading Area Offices...";
        }

        try {
            const url = new URL(officeUrl, window.location.origin);
            url.searchParams.set("headquarters_id", hqId);
            const response = await fetch(url, {
                headers: { Accept: "application/json" },
                credentials: "same-origin",
            });
            if (!response.ok) {
                throw new Error(`HTTP ${response.status}`);
            }
            const payload = await response.json();
            if (token !== officeRequestToken) {
                return;
            }

            payload.options.forEach((option) => {
                officeSelect.add(new Option(option.text, option.id));
            });
            officeSelect.disabled = payload.options.length === 0;
            if (officeMessage) {
                officeMessage.textContent = payload.options.length
                    ? ""
                    : payload.message || "No active Area Offices are available for this Headquarters.";
            }
        } catch (error) {
            if (token !== officeRequestToken) {
                return;
            }
            officeSelect.disabled = true;
            if (officeMessage) {
                officeMessage.textContent = "Unable to load Area Offices. Please refresh and try again.";
            }
            console.error("Failed to load Area Offices:", error);
        }
    };

    const loadFeeders = async () => {
        if (!feederSelect || !feederUrl) {
            return;
        }
        const officeId = officeSelect.value;
        resetSelect(feederSelect, "Select a Feeder");
        if (!officeId) {
            if (feederMessage) {
                feederMessage.textContent = "Select an Area Office first to load its Feeders.";
            }
            return;
        }

        const token = ++feederRequestToken;
        if (feederMessage) {
            feederMessage.textContent = "Loading Feeders...";
        }

        try {
            const url = new URL(feederUrl, window.location.origin);
            url.searchParams.set("area_office_id", officeId);
            const response = await fetch(url, {
                headers: { Accept: "application/json" },
                credentials: "same-origin",
            });
            if (!response.ok) {
                throw new Error(`HTTP ${response.status}`);
            }
            const payload = await response.json();
            if (token !== feederRequestToken) {
                return;
            }

            payload.options.forEach((option) => {
                feederSelect.add(new Option(option.text, option.id));
            });
            feederSelect.disabled = payload.options.length === 0;
            if (feederMessage) {
                feederMessage.textContent = payload.options.length
                    ? ""
                    : payload.message || "No active Feeders are available for this Area Office.";
            }
        } catch (error) {
            if (token !== feederRequestToken) {
                return;
            }
            feederSelect.disabled = true;
            if (feederMessage) {
                feederMessage.textContent = "Unable to load Feeders. Please refresh and try again.";
            }
            console.error("Failed to load Feeders:", error);
        }
    };

    hqSelect.addEventListener("change", loadAreaOffices);
    if (feederSelect && feederUrl) {
        officeSelect.addEventListener("change", loadFeeders);
    }

    if (!hqSelect.value || officeSelect.options.length <= 1) {
        officeSelect.disabled = true;
    } else {
        officeSelect.disabled = false;
    }

    if (feederSelect) {
        if (!officeSelect.value || feederSelect.options.length <= 1) {
            feederSelect.disabled = true;
        } else {
            feederSelect.disabled = false;
        }
    }
});
