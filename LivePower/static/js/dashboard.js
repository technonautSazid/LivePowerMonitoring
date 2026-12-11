document.addEventListener("DOMContentLoaded", () => {
    const shell = document.getElementById("appShell");
    const sidebar = document.getElementById("appSidebar");
    const toggle = document.getElementById("sidebarToggle");
    const scrim = document.getElementById("sidebarScrim");
    const mobileNavigation = window.matchMedia("(max-width: 850px)");

    if (shell && sidebar && toggle) {
        const syncNavigation = (open, moveFocus = false) => {
            if (mobileNavigation.matches) {
                shell.classList.toggle("sidebar-open", open);
                document.body.classList.toggle("navigation-open", open);
                sidebar.inert = !open;
                toggle.setAttribute("aria-expanded", String(open));
                if (moveFocus && open) {
                    sidebar.querySelector("a, button")?.focus();
                } else if (moveFocus) {
                    toggle.focus();
                }
            } else {
                shell.classList.toggle("sidebar-collapsed", !open);
                sidebar.inert = false;
                toggle.setAttribute("aria-expanded", String(open));
            }
        };

        syncNavigation(!mobileNavigation.matches);
        toggle.addEventListener("click", () => {
            const isOpen = mobileNavigation.matches
                ? shell.classList.contains("sidebar-open")
                : !shell.classList.contains("sidebar-collapsed");
            syncNavigation(!isOpen, true);
        });
        scrim?.addEventListener("click", () => syncNavigation(false, true));
        sidebar.addEventListener("click", (event) => {
            if (mobileNavigation.matches && event.target.closest("a")) {
                syncNavigation(false);
            }
        });
        document.addEventListener("keydown", (event) => {
            if (event.key === "Escape" && shell.classList.contains("sidebar-open")) {
                syncNavigation(false, true);
            }
        });
        mobileNavigation.addEventListener("change", (event) => {
            shell.classList.remove("sidebar-open", "sidebar-collapsed");
            document.body.classList.remove("navigation-open");
            sidebar.inert = event.matches;
            toggle.setAttribute("aria-expanded", String(!event.matches));
        });
    }

    document.querySelectorAll("[data-validate-form]").forEach((form) => {
        form.querySelectorAll("[data-invalid='true'] input, [data-invalid='true'] select, [data-invalid='true'] textarea").forEach((field) => {
            field.classList.add("is-invalid");
        });

        form.addEventListener("submit", (event) => {
            form.classList.add("was-validated");
            if (!form.checkValidity()) {
                event.preventDefault();
                form.reportValidity();
                form.querySelector(":invalid")?.focus();
                return;
            }

            const activeCheckbox = form.querySelector("input[name='is_active']");
            if (
                form.dataset.confirmDeactivation === "true"
                && activeCheckbox
                && !activeCheckbox.checked
                && !window.confirm("Deactivate this account? The user will no longer be able to sign in.")
            ) {
                event.preventDefault();
                activeCheckbox.focus();
            }
        });
    });

    const userSearch = document.getElementById("userSearch");
    const roleFilter = document.getElementById("roleFilter");
    const statusFilter = document.getElementById("statusFilter");
    const filterEmpty = document.getElementById("filterEmpty");

    if (userSearch && roleFilter && statusFilter && filterEmpty) {
        const rows = [...document.querySelectorAll("[data-user-row]")];
        const applyFilters = () => {
            const query = userSearch.value.trim().toLocaleLowerCase();
            const selectedRole = roleFilter.value;
            const selectedStatus = statusFilter.value;
            let visibleRows = 0;

            rows.forEach((row) => {
                const matchesQuery = row.textContent.toLocaleLowerCase().includes(query);
                const matchesRole = !selectedRole || row.dataset.role === selectedRole;
                const matchesStatus = !selectedStatus || row.dataset.status === selectedStatus;
                const visible = matchesQuery && matchesRole && matchesStatus;
                row.hidden = !visible;
                visibleRows += Number(visible);
            });

            filterEmpty.classList.toggle("d-none", visibleRows > 0 || rows.length === 0);
            filterEmpty.setAttribute("aria-hidden", String(visibleRows > 0 || rows.length === 0));
        };

        userSearch.addEventListener("input", applyFilters);
        roleFilter.addEventListener("change", applyFilters);
        statusFilter.addEventListener("change", applyFilters);
    }

    document.querySelectorAll("[data-confirm-action]").forEach((form) => {
        form.addEventListener("submit", (event) => {
            if (!window.confirm(form.dataset.confirmMessage)) {
                event.preventDefault();
            }
        });
    });

    const registrationSearch = document.getElementById("registrationRequestSearch");
    const registrationRoleFilter = document.getElementById("registrationRoleFilter");
    const registrationStatusFilter = document.getElementById("registrationStatusFilter");
    const registrationFilterEmpty = document.getElementById("registrationRequestFilterEmpty");

    if (
        registrationSearch
        && registrationRoleFilter
        && registrationStatusFilter
        && registrationFilterEmpty
    ) {
        const rows = [...document.querySelectorAll("[data-registration-row]")];
        const applyRegistrationFilters = () => {
            const query = registrationSearch.value.trim().toLocaleLowerCase();
            const selectedRole = registrationRoleFilter.value;
            const selectedStatus = registrationStatusFilter.value;
            let visibleRows = 0;

            rows.forEach((row) => {
                const matchesQuery = row.dataset.search.toLocaleLowerCase().includes(query);
                const matchesRole = !selectedRole || row.dataset.role === selectedRole;
                const matchesStatus = !selectedStatus || row.dataset.status === selectedStatus;
                const visible = matchesQuery && matchesRole && matchesStatus;
                row.hidden = !visible;
                visibleRows += Number(visible);
            });

            const hasNoMatches = visibleRows === 0 && rows.length > 0;
            registrationFilterEmpty.classList.toggle("d-none", !hasNoMatches);
            registrationFilterEmpty.setAttribute("aria-hidden", String(!hasNoMatches));
        };

        registrationSearch.addEventListener("input", applyRegistrationFilters);
        registrationRoleFilter.addEventListener("change", applyRegistrationFilters);
        registrationStatusFilter.addEventListener("change", applyRegistrationFilters);
    }
});
