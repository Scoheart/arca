// Included inside the pinned transport's controller module by build.py.
// A normal reconnect reuses the cached enrollment and never sends the version.
impl RemoteControlHandle {
    pub async fn sync_host_metadata(&self) -> io::Result<()> {
        let session = self.inner.session();
        session.run(async {
            session.ensure_remote_control_allowed_io()?;
            if !session.desired_state_tx.borrow().is_enabled() {
                return Err(pairing_unavailable_error());
            }
            let mut current = session.current_enrollment.lock_for_request().await?;
            let auth = load_remote_control_auth(&session.auth_manager)
                .await
                .map_err(|_| pairing_unavailable_error())?;
            let status = session.status();
            let previous = current.as_ref()
                .filter(|e| e.account_id == auth.account_id
                    && status.environment_id.as_ref() == Some(&e.environment_id))
                .ok_or_else(pairing_unavailable_error)?;
            session.current_enrollment.check_retry_after()?;
            let result = enroll_remote_control_server(
                &previous.remote_control_target,
                &auth,
                &status.installation_id,
                &status.server_name,
            ).await;
            let updated = session.current_enrollment.record_retry_after(result)?;
            // Reuse the upstream account/server/environment identity check. Do
            // not persist a new identity or revoke any existing controller.
            if !replace_current_enrollment(&mut current, &updated) {
                return Err(io::Error::other("host registration identity changed"));
            }
            Ok(())
        }).await
    }
}
