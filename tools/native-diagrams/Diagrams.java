package seh.diagrams;

import java.io.*;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.*;
import org.eclipse.core.runtime.IStatus;
import org.eclipse.core.runtime.Status;
import org.eclipse.core.runtime.NullProgressMonitor;
import org.eclipse.emf.common.util.URI;
import org.eclipse.emf.ecore.EObject;
import org.eclipse.emf.ecore.util.EcoreUtil;
import org.eclipse.emf.transaction.RecordingCommand;
import org.eclipse.gmf.runtime.notation.Bounds;
import org.eclipse.gmf.runtime.notation.IdentityAnchor;
import org.eclipse.gmf.runtime.notation.Node;
import org.eclipse.sirius.diagram.business.api.helper.graphicalfilters.HideFilterHelper;
import org.eclipse.sirius.business.api.dialect.DialectManager;
import org.eclipse.sirius.business.api.session.Session;
import org.eclipse.sirius.business.api.session.SessionManager;
import org.eclipse.sirius.common.tools.api.resource.ImageFileFormat;
import org.eclipse.sirius.diagram.*;
import org.eclipse.sirius.diagram.business.api.refresh.CanonicalSynchronizerFactory;
import org.eclipse.sirius.diagram.ui.business.api.view.SiriusGMFHelper;
import org.eclipse.sirius.ui.business.api.dialect.DialectUIManager;
import org.eclipse.sirius.ui.business.api.dialect.ExportFormat;
import org.eclipse.sirius.viewpoint.DRepresentationDescriptor;
import org.polarsys.capella.core.sirius.analysis.DiagramServices;
import org.polarsys.capella.core.validation.commandline.ValidationCommandLine;

/** SEH invokes this Capella command on a disposable copy in an isolated workspace. */
public final class Diagrams extends ValidationCommandLine {
    private final NullProgressMonitor monitor = new NullProgressMonitor();
    private final DialectManager dialect = DialectManager.INSTANCE;
    private final Properties plan = new Properties();
    private final Map<String,EObject> elements = new HashMap<>();
    private Session session;
    private Path out;
    private boolean changed;

    @Override
    protected IStatus executeWithinWorkbench() {
        try {
            out = Path.of(System.getenv("SEH_DIAGRAM_JOB"));
            try (var stream = Files.newBufferedReader(out.resolve("plan.properties"))) {
                plan.load(stream);
            }
            var inputs = getAirdFilesFromInput();
            if (inputs.size()!=1) throw new IllegalArgumentException("Expected one AIRD");
            var uri = URI.createPlatformResourceURI(inputs.get(0).getFullPath().toString(), true);
            session = SessionManager.INSTANCE.getSession(uri,monitor);
            if (!session.isOpen()) session.open(monitor);
            if ("seed".equals(System.getenv("SEH_DIAGRAM_MODE"))) {
                nameSeed();
                System.out.println("SEH diagrams complete: seed");
                return Status.OK_STATUS;
            }
            for (var resource: session.getSemanticResources()) {
                for (var it = resource.getAllContents(); it.hasNext();) {
                    EObject obj = it.next();
                    String id = EcoreUtil.getID(obj);
                    if (id!=null) elements.put(id,obj);
                }
            }
            boolean verify = "verify".equals(System.getenv("SEH_DIAGRAM_MODE"));
            for (String key : plan.getProperty("views").split(",")) {
                if (!verify) {
                    var domain = session.getTransactionalEditingDomain();
                    domain.getCommandStack().execute(new RecordingCommand(domain, "SEH " + key) {
                        protected void doExecute() { populate(key); }
                    });
                } else {
                    export(key);
                }
            }
            if (changed && !verify) session.save(monitor);
            System.out.println("SEH diagrams complete: " + (verify ? "verify" : changed ? "save" : "unchanged"));
            return Status.OK_STATUS;
        } catch (Throwable error) {
            error.printStackTrace();
            return new Status(IStatus.ERROR,"seh.diagrams",error.getMessage(),error);
        } finally {
            if (session!=null && session.isOpen()) session.close(monitor);
        }
    }

    // Only for a new, empty project. Python renames its two local files after close.
    private void nameSeed() {
        var analysis = (org.eclipse.sirius.viewpoint.DAnalysis)
                session.getSessionResource().getContents().get(0);
        if (!dialect.getAllRepresentationDescriptors(session).isEmpty()
                || analysis.getSemanticResources().size()!=2)
            throw new IllegalArgumentException("Expected empty seed");
        var domain=session.getTransactionalEditingDomain();
        domain.getCommandStack().execute(new RecordingCommand(domain,"Name seed resources") {
            protected void doExecute() {
                var refs=analysis.getSemanticResources();
                for (int i=0; i<refs.size(); i++) {
                    URI old=refs.get(i).getResourceURI();
                    String name=plan.getProperty("name")+"."+old.fileExtension();
                    URI path=old.trimSegments(1).appendSegment(URI.encodeSegment(name,false));
                    refs.set(i,new org.eclipse.sirius.business.api.resource.ResourceDescriptor(path));
                }
            }
        });
        session.save(monitor);
    }

    private String get(String key, String field) {
        return Objects.requireNonNull(plan.getProperty(key+"."+field),key+"."+field);
    }

    private List<String> csv(String key, String field) {
        String raw = plan.getProperty(key + "." + field, "").trim();
        if (raw.isEmpty()) return List.of();
        return Arrays.asList(raw.split(","));
    }

    private EObject representingPart(EObject component) {
        var feat = component.eClass().getEStructuralFeature("representingParts");
        if (feat != null) {
            Object val = component.eGet(feat);
            if (val instanceof List<?> parts && !parts.isEmpty() && parts.get(0) instanceof EObject part) {
                return part;
            }
        }
        return component;
    }

    private boolean isActor(EObject component) {
        var feat = component.eClass().getEStructuralFeature("actor");
        if (feat != null) {
            Object val = component.eGet(feat);
            if (val instanceof Boolean b) return b;
        }
        return false;
    }

    private EObject element(String id) {
        return Objects.requireNonNull(elements.get(id),"Missing semantic element "+id);
    }

    private DDiagram diagram(String key, boolean verify) {
        String name=get(key,"name"), expected=get(key,"uid"), type=get(key,"type");
        var target=element(get(key,"root"));
        for (DRepresentationDescriptor desc : dialect.getAllRepresentationDescriptors(session)) {
            if (!name.equals(desc.getName()) && !expected.equals(desc.getUid())) continue;
            if (!name.equals(desc.getName()) || !type.equals(desc.getDescription().getName())
                    || target!=desc.getTarget() || (!expected.equals(desc.getUid()) && !(verify && expected.isEmpty()))) {
                throw new IllegalStateException("Unexpected diagram identity: "+name);
            }
            System.out.println("SEH descriptor " + key + " " + desc.getUid());
            return (DDiagram) desc.getRepresentation();
        }
        if (verify || !expected.isEmpty()) throw new IllegalStateException("Missing diagram: "+name);
        var description=dialect.getAvailableRepresentationDescriptions(session.getSelectedViewpoints(false),target)
            .stream().filter(d -> type.equals(d.getName())).findFirst()
            .orElseThrow(() -> new IllegalArgumentException("Viewpoint unavailable: "+type));
        changed=true;
        return (DDiagram) dialect.createRepresentation(name,target,description,session,monitor);
    }

    private Map<EObject,DDiagramElement> index(DDiagram diagram) {
        Map<EObject,DDiagramElement> views=new HashMap<>();
        for (var view: diagram.getDiagramElements()) views.put(view.getTarget(),view);
        return views;
    }

    // Capella can already have synchronized a hidden port or edge. Reuse its
    // identity when that specific exchange is requested in a later plan.
    private void reveal(DDiagramElement view) {
        HideFilterHelper.INSTANCE.reveal(view);
        view.setVisible(true);
        var notation=SiriusGMFHelper.getGmfView(view);
        if (notation!=null) notation.setVisible(true);
    }

    private void populate(String key) {
        if ("architecture".equals(plan.getProperty(key + ".kind", "dataflow"))) {
            populateArchitecture(key);
            return;
        }
        DDiagram d=diagram(key,false);
        var services=DiagramServices.getDiagramServices();
        var views=index(d);
        var original = new HashSet<>(views.keySet());
        String prefix=get(key,"mapping");
        boolean oa=prefix.equals("OAIB");
        var fm=services.getContainerMapping(d,oa ? "OAIB Operational Activity" : prefix+"_Function");
        var em=services.getEdgeMapping(d,oa ? "OAIB Interaction" : prefix+"_Exchange");
        var pm=oa ? null : services.getBorderedNodeMapping(d,prefix+"_Pin");
        Set<EObject> added=new HashSet<>();
        for (String id:get(key,"nodes").split(",")) {
            var obj=element(id);
            if (views.containsKey(obj)) continue;
            views.put(obj,Objects.requireNonNull(services.createContainer(fm,obj,d,d),id));
            added.add(obj);
        }
        for (String id:get(key,"edges").split(",")) {
            var flow=element(id);
            boolean exists = views.containsKey(flow);
            var ends=get(key,id).split(",");
            EdgeTarget[] pair=new EdgeTarget[2];
            for (int i=0;i<2;i++) {
                var end=element(ends[i]);
                if (!views.containsKey(end) && !oa) {
                    var owner=(DNodeContainer)views.get(end.eContainer());
                    views.put(end,Objects.requireNonNull(services.createBorderedNode(pm,end,owner,d),ends[i]));
                    added.add(end);
                }
                if (!oa && !views.get(end).isVisible()) {
                    reveal(views.get(end));
                    added.add(end);
                }
                pair[i]=(EdgeTarget) Objects.requireNonNull(views.get(end),ends[i]);
            }
            if (exists) {
                if (!views.get(flow).isVisible()) {
                    reveal(views.get(flow));
                    added.add(flow);
                }
                continue;
            }
            Objects.requireNonNull(services.createEdge(em,pair[0],pair[1],flow),id);
            added.add(flow);
        }
        if (added.isEmpty()) return;
        changed=true;
        dialect.refresh(d,monitor);
        // Capella synchronizes additional exchanges between visible functions.
        // Hide only auto-added views outside the plan. Never hide original views.
        for (var view : List.copyOf(d.getDiagramElements())) {
            if (!original.contains(view.getTarget()) && !added.contains(view.getTarget())
                    && (view instanceof DEdge || view instanceof DNode)) {
                HideFilterHelper.INSTANCE.hide(view);
                view.setVisible(false);
            }
        }
        var gmf=Objects.requireNonNull(SiriusGMFHelper.getGmfDiagram(d),"GMF diagram");
        var sync=CanonicalSynchronizerFactory.INSTANCE.createCanonicalSynchronizer(gmf);
        sync.storeViewsToArrange(false);
        sync.synchronize();
        sync.postCreation();
        views=index(d);
        for (var obj:added) {
            var view=Objects.requireNonNull(views.get(obj),"Missing after refresh: "+EcoreUtil.getID(obj));
            if (view instanceof DEdge flow) {
                var edge=SiriusGMFHelper.getGmfEdge(flow);
                String[] style=get(key,"edge-"+EcoreUtil.getID(obj)).split(",");
                for (var child:edge.getChildren()) {
                    if (child instanceof Node label && "6001".equals(label.getType())
                            && label.getLayoutConstraint() instanceof Bounds position) {
                        position.setY(Integer.parseInt(style[0]));
                    }
                }
                if (oa) {
                    boolean forward=style[1].equals("1");
                    ((IdentityAnchor)edge.getSourceAnchor()).setId(forward ? "(1.0,0.28)" : "(0.0,0.72)");
                    ((IdentityAnchor)edge.getTargetAnchor()).setId(forward ? "(0.0,0.28)" : "(1.0,0.72)");
                }
                continue;
            }
            var node=Objects.requireNonNull(SiriusGMFHelper.getGmfNode(view),"Missing GMF node");
            var box=(Bounds)node.getLayoutConstraint();
            int[] pos=Arrays.stream(get(key,EcoreUtil.getID(obj)).split(",")).mapToInt(Integer::parseInt).toArray();
            box.setX(pos[0]); box.setY(pos[1]); box.setWidth(pos[2]); box.setHeight(pos[3]);
        }
    }

    private void populateArchitecture(String key) {
        DDiagram d = diagram(key, false);
        var services = DiagramServices.getDiagramServices();
        var views = index(d);
        var original = new HashSet<>(views.keySet());
        String mapping = get(key, "mapping");
        boolean oa = mapping.equals("OAB");
        boolean sab = mapping.equals("SAB");
        boolean lab = mapping.equals("LAB");
        boolean pab = mapping.equals("PAB");

        var fnMap = services.getNodeMapping(
                d,
                oa ? "OAB_Activity" : sab ? "CA System Function" : lab ? "LAB Logical Function" : "PAB_PhysicalFunction"
        );
        var feEdgeMap = services.getEdgeMapping(
                d,
                oa ? "OAB Interaction"
                        : sab ? "CA DataFlow between Function"
                        : lab ? "LAB DataFlow between Function"
                        : "PAB_FunctionExchange"
        );
        var ceEdgeMap = services.getEdgeMapping(
                d,
                oa ? "OAB_CommunicationMean"
                        : sab ? "CA Data Flow Between Actors and System"
                        : lab ? "LAB DataFlow between Logical Components"
                        : "PAB_Exchange"
        );
        var plEdgeMap = pab ? services.getEdgeMapping(d, "PAB_PhysicalLink") : null;
        var fnPortMap = oa ? null : services.getBorderedNodeMapping(
                d,
                sab ? "CA Flow Port on System Function" : lab ? "LAB Flow Port on Logical Function" : "PAB_Port"
        );
        var compPortMap = oa ? null : services.getBorderedNodeMapping(
                d,
                sab ? "CA Component Port" : lab ? "LAB ComponentPort" : "PAB_Port"
        );
        var physPortMap = pab ? services.getBorderedNodeMapping(d, "PAB_Port") : null;

        Map<String, String> deployedOn = new HashMap<>();
        for (String pair : csv(key, "deployments")) {
            String[] parts = pair.split(":");
            if (parts.length == 2) deployedOn.put(parts[0], parts[1]);
        }
        Map<String, String> fnOwner = new HashMap<>();
        for (String pair : csv(key, "owners")) {
            String[] parts = pair.split(":");
            if (parts.length == 2) fnOwner.put(parts[0], parts[1]);
        }

        List<String> compIds = csv(key, "components");
        Set<String> compSet = new HashSet<>(compIds);
        Map<String, EObject> targetByCompId = new HashMap<>();
        for (String cid : compIds) {
            EObject comp = element(cid);
            targetByCompId.put(cid, oa ? comp : representingPart(comp));
        }

        // Create containers top-down: parents/hosts before nested/deployed children.
        Set<EObject> added = new HashSet<>();
        Map<EObject, String> idForBounds = new HashMap<>();
        Set<String> placedComps = new HashSet<>();
        for (int pass = 0; pass < compIds.size() + 1 && placedComps.size() < compIds.size(); pass++) {
            for (String cid : compIds) {
                if (placedComps.contains(cid)) continue;
                EObject comp = element(cid);
                String hostId = deployedOn.get(cid);
                String parentId = null;
                boolean isDeploy = false;
                if (hostId != null && compSet.contains(hostId)) {
                    parentId = hostId;
                    isDeploy = true;
                } else if (comp.eContainer() != null) {
                    String pid = EcoreUtil.getID(comp.eContainer());
                    if (pid != null && compSet.contains(pid)) parentId = pid;
                }
                if (parentId != null && !placedComps.contains(parentId)) continue;
                EObject semTarget = targetByCompId.get(cid);
                if (!views.containsKey(semTarget)) {
                    String cmName = oa ? "OAB_Entity1"
                            : sab ? (isActor(comp) ? "System Actors" : "System System")
                            : lab ? "LAB Logical Component"
                            : (isDeploy ? "PAB_Deployment" : "PAB_PC");
                    var cm = services.getContainerMapping(d, cmName);
                    var container = parentId == null
                            ? (DragAndDropTarget) d
                            : (DragAndDropTarget) Objects.requireNonNull(views.get(targetByCompId.get(parentId)), parentId);
                    views.put(semTarget, Objects.requireNonNull(services.createContainer(cm, semTarget, container, d), cid));
                    added.add(semTarget);
                    idForBounds.put(semTarget, cid);
                } else if (get(key, "uid").isEmpty()) {
                    // On newly created SAB/LAB/PAB diagrams, Capella pre-creates the root System container at (0,0).
                    added.add(semTarget);
                    idForBounds.put(semTarget, cid);
                }
                placedComps.add(cid);
            }
        }

        // Create allocated functions inside their component containers.
        for (String fid : csv(key, "functions")) {
            EObject fn = element(fid);
            if (views.containsKey(fn)) continue;
            String ownerCid = Objects.requireNonNull(fnOwner.get(fid), "Missing owner for " + fid);
            var container = (DragAndDropTarget) Objects.requireNonNull(views.get(targetByCompId.get(ownerCid)), ownerCid);
            views.put(fn, Objects.requireNonNull(services.createNode(fnMap, fn, container, d), fid));
            added.add(fn);
            idForBounds.put(fn, fid);
        }

        // Create functional & component exchanges.
        for (String eid : csv(key, "edges")) {
            EObject flow = element(eid);
            String flowKind = get(key, "kind-" + eid);
            boolean isFe = "FunctionalExchange".equals(flowKind);
            var ends = get(key, eid).split(",");
            EdgeTarget[] pair = new EdgeTarget[2];
            for (int i = 0; i < 2; i++) {
                EObject end = element(ends[i]);
                EObject endTarget = (oa && isFe) ? end : end;
                if (!views.containsKey(endTarget) && !(oa && isFe)) {
                    EObject portOwner = end.eContainer();
                    EObject ownerViewKey = isFe ? portOwner : (oa ? portOwner : representingPart(portOwner));
                    var ownerView = (DragAndDropTarget) Objects.requireNonNull(views.get(ownerViewKey), ends[i]);
                    var pm = isFe ? fnPortMap : compPortMap;
                    views.put(endTarget, Objects.requireNonNull(services.createBorderedNode(pm, endTarget, ownerView, d), ends[i]));
                    added.add(endTarget);
                    if (plan.getProperty(key + "." + ends[i]) != null) {
                        idForBounds.put(endTarget, ends[i]);
                    }
                }
                if (!views.get(endTarget).isVisible()) {
                    reveal(views.get(endTarget));
                    added.add(endTarget);
                }
                pair[i] = (EdgeTarget) Objects.requireNonNull(views.get(endTarget), ends[i]);
            }
            if (views.containsKey(flow)) {
                if (!views.get(flow).isVisible()) {
                    reveal(views.get(flow));
                    added.add(flow);
                }
                continue;
            }
            Objects.requireNonNull(services.createEdge(isFe ? feEdgeMap : ceEdgeMap, pair[0], pair[1], flow), eid);
            added.add(flow);
        }

        // Create PA physical links.
        for (String pid : csv(key, "physical_links")) {
            EObject link = element(pid);
            var ends = get(key, pid).split(",");
            EdgeTarget[] pair = new EdgeTarget[2];
            for (int i = 0; i < 2; i++) {
                EObject port = element(ends[i]);
                if (!views.containsKey(port)) {
                    EObject nodePart = representingPart(port.eContainer());
                    var ownerView = (DragAndDropTarget) Objects.requireNonNull(views.get(nodePart), ends[i]);
                    views.put(port, Objects.requireNonNull(services.createBorderedNode(physPortMap, port, ownerView, d), ends[i]));
                    added.add(port);
                    if (plan.getProperty(key + "." + ends[i]) != null) {
                        idForBounds.put(port, ends[i]);
                    }
                }
                if (!views.get(port).isVisible()) {
                    reveal(views.get(port));
                    added.add(port);
                }
                pair[i] = (EdgeTarget) Objects.requireNonNull(views.get(port), ends[i]);
            }
            if (!views.containsKey(link)) {
                Objects.requireNonNull(services.createEdge(plEdgeMap, pair[0], pair[1], link), pid);
                added.add(link);
            }
        }

        if (added.isEmpty()) return;
        changed = true;
        dialect.refresh(d, monitor);
        for (var view : List.copyOf(d.getDiagramElements())) {
            if (!original.contains(view.getTarget()) && !added.contains(view.getTarget())
                    && (view instanceof DEdge || view instanceof DNode)) {
                HideFilterHelper.INSTANCE.hide(view);
                view.setVisible(false);
            }
        }
        var gmf = Objects.requireNonNull(SiriusGMFHelper.getGmfDiagram(d), "GMF diagram");
        var sync = CanonicalSynchronizerFactory.INSTANCE.createCanonicalSynchronizer(gmf);
        sync.storeViewsToArrange(false);
        sync.synchronize();
        sync.postCreation();
        views = index(d);
        for (var entry : idForBounds.entrySet()) {
            var view = views.get(entry.getKey());
            if (view == null) continue;
            var node = SiriusGMFHelper.getGmfNode(view);
            if (node != null && node.getLayoutConstraint() instanceof Bounds box) {
                int[] pos = Arrays.stream(get(key, entry.getValue()).split(",")).mapToInt(Integer::parseInt).toArray();
                box.setX(pos[0]); box.setY(pos[1]); box.setWidth(pos[2]); box.setHeight(pos[3]);
            }
        }
    }

    private void requireVisible(DDiagramElement view, String id) {
        var notation=SiriusGMFHelper.getGmfView(view);
        if (!view.isVisible() || notation==null || !notation.isVisible())
            throw new IllegalStateException("Hidden or missing view: "+id);
    }

    private void export(String key) throws Exception {
        var d=diagram(key,true);
        var views=index(d);
        if ("architecture".equals(plan.getProperty(key + ".kind", "dataflow"))) {
            boolean oa = "OAB".equals(get(key, "mapping"));
            for (String cid : csv(key, "components")) {
                EObject target = oa ? element(cid) : representingPart(element(cid));
                var view = Objects.requireNonNull(views.get(target), "Missing component on reload: " + cid);
                requireVisible(view, cid);
            }
            for (String fid : csv(key, "functions")) {
                var view = Objects.requireNonNull(views.get(element(fid)), "Missing function on reload: " + fid);
                requireVisible(view, fid);
            }
            for (String eid : csv(key, "edges")) {
                var view = Objects.requireNonNull(views.get(element(eid)), "Missing exchange on reload: " + eid);
                requireVisible(view, eid);
            }
            for (String pid : csv(key, "physical_links")) {
                var view = Objects.requireNonNull(views.get(element(pid)), "Missing physical link on reload: " + pid);
                requireVisible(view, pid);
            }
        } else {
            for (String group : List.of("nodes","edges")) {
                for (String id:get(key,group).split(",")) {
                    var view=Objects.requireNonNull(views.get(element(id)),"Missing on reload: "+id);
                    requireVisible(view,id);
                    if (view instanceof DEdge edge) {
                        var ends=get(key,id).split(",");
                        for (String end:ends) requireVisible(views.get(element(end)),end);
                        if (edge.getSourceNode()!=views.get(element(ends[0])) || edge.getTargetNode()!=views.get(element(ends[1])))
                            throw new IllegalStateException("Wrong exchange endpoints: "+id);
                    }
                }
            }
        }
        var path=new org.eclipse.core.runtime.Path(out.resolve(key+".png").toString());
        var format=new ExportFormat(ExportFormat.ExportDocumentFormat.NONE, ImageFileFormat.PNG,ExportFormat.ScalingPolicy.NO_SCALING);
        DialectUIManager.INSTANCE.export(d,session,path,format,monitor);
    }
}
