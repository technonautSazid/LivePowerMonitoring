document.addEventListener("DOMContentLoaded", () => {
    const form = document.querySelector("[data-hierarchy-cascade]");
    if (!form) {
        return;
    }

    const levels = ["organization", "headquarters", "area_office", "substation"];
    const selectors = Object.fromEntries(
        levels.map((level) => [
            level,
            form.querySelector(`[data-hierarchy-level="${level}"]`),
        ]),
    );
    const message = form.querySelector("[data-cascade-message]");
    const requestTokens = new WeakMap();
    const dependencies = [
        {
            parent: "organization",
            child: "headquarters",
            url: form.dataset.headquartersUrl,
            parameter: "organization_id",
            emptyMessage: "No active Headquarters are available for this PBS Organization.",
        },
        {
            parent: "headquarters",
            child: "area_office",
            url: form.dataset.areaOfficeUrl,
            parameter: "headquarters_id",
            emptyMessage: "No active Area Offices are available for this Headquarters.",
        },
        {
            parent: "area_office",
            child: "substation",
            url: form.dataset.substationUrl,
            parameter: "area_office_id",
            emptyMessage: "No active Substations are available for this Area Office.",
        },
    ].filter(({ child }) => selectors[child]);

    const resetSelect = (select) => {
        const prompt = select.options[0]?.text || "Select an option";
        select.replaceChildren(new Option(prompt, ""));
        select.disabled = true;
    };

    const resetDescendants = (level) => {
        const levelIndex = levels.indexOf(level);
        levels.slice(levelIndex + 1).forEach((childLevel) => {
            const child = selectors[childLevel];
            if (child) {
                resetSelect(child);
            }
        });
        if (message) {
            message.textContent = "";
        }
    };

    const loadOptions = async (dependency) => {
        const { parent, child, url, parameter, emptyMessage } = dependency;
        const parentSelect = selectors[parent];
        const childSelect = selectors[child];
        if (!parentSelect?.value || !url) {
            return;
        }

        const token = (requestTokens.get(childSelect) || 0) + 1;
        requestTokens.set(childSelect, token);
        const prompt = childSelect.options[0]?.text || "Select an option";
        childSelect.replaceChildren(new Option(prompt, ""));
        childSelect.disabled = true;
        if (message) {
            message.textContent = "Loading options...";
        }

        try {
            const endpoint = new URL(url, window.location.origin);
            endpoint.searchParams.set(parameter, parentSelect.value);
            const response = await fetch(endpoint, {
                headers: { Accept: "application/json" },
                credentials: "same-origin",
            });
            if (!response.ok) {
                throw new Error(`The server returned ${response.status}.`);
            }
            const result = await response.json();
            if (requestTokens.get(childSelect) !== token) {
                return;
            }

            result.options.forEach((option) => {
                childSelect.add(new Option(option.text, option.id));
            });
            childSelect.disabled = result.options.length === 0;
            if (message) {
                message.textContent = result.options.length
                    ? ""
                    : result.message || emptyMessage;
            }
        } catch (error) {
            if (requestTokens.get(childSelect) !== token) {
                return;
            }
            childSelect.disabled = true;
            if (message) {
                message.textContent =
                    "Unable to load these options. Refresh the page and try again.";
            }
            console.error("Could not load hierarchy options:", error);
        }
    };

    dependencies.forEach((dependency) => {
        selectors[dependency.child].addEventListener("change", () => {
            resetDescendants(dependency.child);
        });
        selectors[dependency.parent].addEventListener("change", () => {
            resetDescendants(dependency.parent);
            loadOptions(dependency);
        });
    });

    dependencies.forEach(({ parent, child, emptyMessage }) => {
        const parentSelect = selectors[parent];
        const childSelect = selectors[child];
        if (!parentSelect?.value) {
            childSelect.disabled = true;
        } else if (childSelect.options.length <= 1) {
            childSelect.disabled = true;
            if (message) {
                message.textContent = emptyMessage;
            }
        } else {
            childSelect.disabled = false;
        }
    });
});
