package seh.validation;

import org.eclipse.core.resources.IFile;
import org.eclipse.core.runtime.IStatus;
import org.eclipse.core.runtime.NullProgressMonitor;
import org.eclipse.emf.common.util.URI;
import org.eclipse.sirius.business.api.session.Session;
import org.eclipse.sirius.business.api.session.SessionManager;
import org.polarsys.capella.core.validation.commandline.ValidationCommandLine;

/** Open one isolated AIRD session before delegating to Capella's native validator. */
public final class SessionValidation extends ValidationCommandLine {
    @Override
    protected IStatus executeWithinWorkbench() {
        var files = getAirdFilesFromInput();
        if (files.size() != 1) {
            throw new IllegalArgumentException("Expected one AIRD input");
        }
        IFile file = files.get(0);
        URI uri = URI.createPlatformResourceURI(file.getFullPath().toString(), true);
        Session session = SessionManager.INSTANCE.getSession(uri, new NullProgressMonitor());
        try {
            if (!session.isOpen()) {
                session.open(new NullProgressMonitor());
            }
            if (!session.isOpen()) {
                throw new IllegalStateException("Could not open Sirius session");
            }
            System.out.println("SEH Sirius session opened for " + uri);
            return super.executeWithinWorkbench();
        } finally {
            if (session.isOpen()) {
                session.close(new NullProgressMonitor());
            }
        }
    }
}
