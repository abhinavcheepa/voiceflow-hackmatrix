'use strict';

exports.ExposeAuthStore = () => {
    window.AuthStore = {};
    const getMod = (name) => {
        try {
            return window.require ? window.require(name) : null;
        } catch (e) {
            return null;
        }
    };
    window.AuthStore.AppState = (getMod('WAWebSocketModel') || getMod('WAWebBackendSocket') || {}).Socket;
    window.AuthStore.Cmd = (getMod('WAWebCmd') || {}).Cmd;
    window.AuthStore.Conn = (getMod('WAWebConnModel') || {}).Conn;
    window.AuthStore.OfflineMessageHandler = (getMod('WAWebOfflineHandler') || {}).OfflineMessageHandler;
    window.AuthStore.PairingCodeLinkUtils = getMod('WAWebAltDeviceLinkingApi') || {};
    window.AuthStore.Base64Tools = getMod('WABase64') || {};
    window.AuthStore.RegistrationUtils = {
        ...(getMod('WAWebCompanionRegClientUtils') || {}),
        ...(getMod('WAWebAdvSignatureApi') || {}),
        ...(getMod('WAWebUserPrefsInfoStore') || {}),
        ...(getMod('WAWebSignalStoreApi') || {}),
    };
};
