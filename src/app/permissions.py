from enum import StrEnum


class Permission(StrEnum):
    DRAFT_MANAGE = "draft.manage"
    REQUEST_SUBMIT = "request.submit"
    REQUEST_VIEW = "request.view"
    MODULE_CONFIGURE = "module.configure"
