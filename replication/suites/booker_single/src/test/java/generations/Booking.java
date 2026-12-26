package generations;

import io.restassured.response.Response;
import org.testng.Assert;
import org.testng.annotations.Test;

import static config.RestfulBookerAPI.*;
import static io.restassured.RestAssured.given;

public class Booking {

    public Response getBookings(String firstname, String lastname, String checkin, String checkout) {
        return given()
                .header("Content-Type", "application/json")
                .queryParam("firstname", firstname)
                .queryParam("lastname", lastname)
                .queryParam("checkin", checkin)
                .queryParam("checkout", checkout)
                .when()
                .get(BASE_URL + "/booking");
    }

    public Response createBooking(String firstname, String lastname, int totalprice, boolean depositpaid, String checkin, String checkout, String additionalneeds) {
        String bookingJson = String.format("{\"firstname\":\"%s\",\"lastname\":\"%s\",\"totalprice\":%d,\"depositpaid\":%b,\"bookingdates\":{\"checkin\":\"%s\",\"checkout\":\"%s\"},\"additionalneeds\":\"%s\"}",
                firstname, lastname, totalprice, depositpaid, checkin, checkout, additionalneeds);
        
        return given()
                .header("Content-Type", "application/json")
                .body(bookingJson)
                .when()
                .post(BASE_URL + "/booking");
    }

    @Test
    public void getBookingHappyPath() {
        Response response = getBookings(null, null, null, null);
        Assert.assertEquals(response.getStatusCode(), STATUS_CODE_SUCCESS);
        Assert.assertTrue(response.getBody().asString().contains("bookingid"));
    }

    @Test
    public void getBookingByFirstname() {
        Response response = getBookings("John", null, null, null);
        Assert.assertEquals(response.getStatusCode(), STATUS_CODE_SUCCESS);
        Assert.assertTrue(response.getBody().asString().contains("John"));
    }

    @Test
    public void getBookingByLastname() {
        Response response = getBookings(null, "Doe", null, null);
        Assert.assertEquals(response.getStatusCode(), STATUS_CODE_SUCCESS);
        Assert.assertTrue(response.getBody().asString().contains("Doe"));
    }

    @Test
    public void getBookingByCheckinDate() {
        Response response = getBookings(null, null, "2023-01-01", null);
        Assert.assertEquals(response.getStatusCode(), STATUS_CODE_SUCCESS);
        // Check if the response contains bookings after the checkin date
    }

    @Test
    public void getBookingByCheckoutDate() {
        Response response = getBookings(null, null, null, "2023-01-10");
        Assert.assertEquals(response.getStatusCode(), STATUS_CODE_SUCCESS);
        // Check if the response contains bookings before the checkout date
    }

    @Test
    public void getBookingWithInvalidFirstname() {
        Response response = getBookings("InvalidName", null, null, null);
        Assert.assertEquals(response.getStatusCode(), STATUS_CODE_SUCCESS);
        Assert.assertEquals(response.getBody().asString(), "[]"); // Expecting an empty array
    }

    @Test
    public void createBookingHappyPath() {
        Response response = createBooking("John", "Doe", 100, true, "2023-01-01", "2023-01-10", "None");
        Assert.assertEquals(response.getStatusCode(), STATUS_CODE_SUCCESS);
        Assert.assertTrue(response.getBody().asString().contains("bookingid"));
    }

    @Test
    public void createBookingWithMissingFields() {
        Response response = createBooking(null, "Doe", 100, true, "2023-01-01", "2023-01-10", "None");
        Assert.assertEquals(response.getStatusCode(), 400); // Expecting bad request
    }

    @Test
    public void createBookingWithInvalidDates() {
        Response response = createBooking("John", "Doe", 100, true, "invalid-date", "2023-01-10", "None");
        Assert.assertEquals(response.getStatusCode(), 400); // Expecting bad request
    }

    @Test
    public void createBookingWithNegativePrice() {
        Response response = createBooking("John", "Doe", -100, true, "2023-01-01", "2023-01-10", "None");
        Assert.assertEquals(response.getStatusCode(), 400); // Expecting bad request
    }

    @Test
    public void createBookingWithEmptyAdditionalNeeds() {
        Response response = createBooking("John", "Doe", 100, true, "2023-01-01", "2023-01-10", "");
        Assert.assertEquals(response.getStatusCode(), STATUS_CODE_SUCCESS);
        Assert.assertTrue(response.getBody().asString().contains("bookingid"));
    }
}