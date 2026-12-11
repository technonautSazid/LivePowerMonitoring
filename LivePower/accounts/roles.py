from .models import MANAGEMENT_ROLES, User


ROLE_DASHBOARD_URLS = {
    User.Role.SYSTEM_ADMINISTRATOR: "dashboard:admin",
    User.Role.ASSISTANT_GENERAL_MANAGER: "dashboard:agm",
    User.Role.DEPUTY_GENERAL_MANAGER: "dashboard:agm",
    User.Role.GENERAL_MANAGER: "dashboard:agm",
    User.Role.ELECTRICAL_ENGINEER: "dashboard:engineer",
    User.Role.FIELD_TECHNICIAN: "dashboard:technician",
    User.Role.CUSTOMER_SUPPORT_OFFICER: "dashboard:support",
    User.Role.ELECTRICITY_CONSUMER: "dashboard:consumer",
    User.Role.MONITORING_TEAM: "dashboard:monitoring",
}

MODULES = (
    ("substations", "Substation Management"),
    ("feeders", "Feeder Management"),
    ("faults", "Fault Management"),
    ("maintenance", "Maintenance Management"),
    ("complaints", "Customer Complaints"),
    ("billing", "Billing & Payments"),
    ("notifications", "Notifications"),
    ("reports", "Reports & Analytics"),
    ("settings", "Settings"),
)

MODULE_ACCESS = {
    "substations": {
        User.Role.SYSTEM_ADMINISTRATOR,
        *MANAGEMENT_ROLES,
        User.Role.ELECTRICAL_ENGINEER,
    },
    "feeders": {
        User.Role.SYSTEM_ADMINISTRATOR,
        *MANAGEMENT_ROLES,
        User.Role.ELECTRICAL_ENGINEER,
        User.Role.FIELD_TECHNICIAN,
        User.Role.MONITORING_TEAM,
    },
    "faults": {
        User.Role.SYSTEM_ADMINISTRATOR,
        *MANAGEMENT_ROLES,
        User.Role.ELECTRICAL_ENGINEER,
        User.Role.FIELD_TECHNICIAN,
        User.Role.MONITORING_TEAM,
    },
    "maintenance": {
        User.Role.SYSTEM_ADMINISTRATOR,
        *MANAGEMENT_ROLES,
        User.Role.ELECTRICAL_ENGINEER,
        User.Role.FIELD_TECHNICIAN,
    },
    "complaints": {
        User.Role.SYSTEM_ADMINISTRATOR,
        *MANAGEMENT_ROLES,
        User.Role.CUSTOMER_SUPPORT_OFFICER,
        User.Role.ELECTRICITY_CONSUMER,
    },
    "billing": {
        User.Role.SYSTEM_ADMINISTRATOR,
        *MANAGEMENT_ROLES,
        User.Role.CUSTOMER_SUPPORT_OFFICER,
        User.Role.ELECTRICITY_CONSUMER,
    },
    "notifications": {
        User.Role.SYSTEM_ADMINISTRATOR,
        *MANAGEMENT_ROLES,
        User.Role.ELECTRICAL_ENGINEER,
        User.Role.FIELD_TECHNICIAN,
        User.Role.CUSTOMER_SUPPORT_OFFICER,
        User.Role.ELECTRICITY_CONSUMER,
        User.Role.MONITORING_TEAM,
    },
    "reports": {
        User.Role.SYSTEM_ADMINISTRATOR,
        *MANAGEMENT_ROLES,
        User.Role.ELECTRICAL_ENGINEER,
        User.Role.MONITORING_TEAM,
    },
    "settings": {
        User.Role.SYSTEM_ADMINISTRATOR,
        *MANAGEMENT_ROLES,
        User.Role.ELECTRICAL_ENGINEER,
        User.Role.ELECTRICITY_CONSUMER,
    },
}
