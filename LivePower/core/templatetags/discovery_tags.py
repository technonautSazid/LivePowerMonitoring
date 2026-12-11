from django import template


register = template.Library()


@register.filter
def getattr_field(record, field_name):
    if not record:
        return "-"
    value = record
    for attribute in field_name.split("__"):
        if attribute == "full_name" and callable(
            getattr(value, "get_full_name", None)
        ):
            value = value.get_full_name() or getattr(value, "username", "")
        elif attribute == "role" and callable(
            getattr(value, "get_role_display", None)
        ):
            value = value.get_role_display()
        elif attribute == "designation" and callable(
            getattr(value, "get_designation_display", None)
        ):
            value = value.get_designation_display()
        elif attribute == "application_status" and callable(
            getattr(value, "get_application_status_display", None)
        ):
            value = value.get_application_status_display()
        else:
            value = getattr(value, attribute, None)
        if value is None:
            return "-"
    if hasattr(value, "all"):
        return ", ".join(str(item) for item in value.all())
    if hasattr(value, "__str__") and callable(getattr(value, "get_", None)):
        return str(value)
    if value is True:
        return "Active"
    if value is False:
        return "Inactive"
    return value if value not in (None, "") else "-"


@register.filter
def field_label(field_name, config=None):
    labels = config.get("field_labels", {}) if isinstance(config, dict) else config
    if labels and field_name in labels:
        return labels[field_name]
    return field_name.replace("__", " ").replace("_", " ").title()
